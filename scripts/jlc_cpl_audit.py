#!/usr/bin/env python3
"""JLCPCB PCBA footprint, centroid, and TOP/BOTTOM rotation auditor for KiCad PCBs.

Zero external dependencies (pure Python stdlib S-expression parser) so it runs
inside any repo's Docker container, CI runner, or pre-spend adversarial audit.

Catches the 4 classic board-killing JLCPCB PCBA defects:
  1. BOM <-> CPL designator mismatches or missing LCSC part numbers.
  2. KiCad 10 B.Cu Flip() 180-degree rotation bug (exporting raw GetOrientationDegrees()
     into JLCPCB CPL flips every unrotated bottom IC/diode/passive upside down).
  3. Per-LCSC / per-package zero-angle mismatches (verifies actual PCB copper Pad-1
     vector against JLCPCB's native Pin-1 direction rotated by CPL Rotation on both sides).
  4. Footprint size / pad-count / centroid traps (undersized custom DO-218AB or 6x5 WSON-8,
     2-pad switch stubs for 4-pad switches, and edge-origin connectors like HRO TYPE-C-31-M-12
     whose KiCad origin sits 1.5 mm away from the JLCPCB pick-and-place centroid).
  5. Parts that need a board cut-out the footprint lacks, and mirrored pad numbering.

A part this script has no reference for is reported as NOT CHECKED, never as a pass. Each part needs
a verified record in parts/<LCSC>.json (every pad is compared with JLC's own, see parts/README.md), or a known
footprint size AND a known Pin-1 orientation in the tables below; 2-pad chip R/C/L/FB/F on a standard size need only the size.

Exit codes: 0 = PASS (every part checked), 1 = FAIL, 2 = usage error, 3 = NOT CHECKED (blocks a release too).

Usage:
    python3 jlc_cpl_audit.py path/to/board.kicad_pcb path/to/bom_jlc.csv path/to/cpl_jlc.csv [--json]
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


@dataclass(frozen=True)
class PadInfo:
    number: str
    lx: float
    ly: float
    sx: float
    sy: float
    net: str = ""


@dataclass(frozen=True)
class FootprintInfo:
    ref: str
    lib_id: str
    layer: str  # "Top" or "Bottom"
    x: float
    y: float
    rot: float
    pads: tuple[PadInfo, ...]
    has_cutout: bool = False  # footprint carries an NPTH pad or Edge.Cuts shape

    def pad_world_xy(self, pad: PadInfo) -> tuple[float, float]:
        """Convert KiCad footprint-local pad (lx, ly) to world (wx, wy) in Y-down KiCad coords."""
        # KiCad stores pad coordinates in the unrotated footprint frame; for B.Cu footprints
        # KiCad mirrors Y/X via the footprint orientation + layer flip.
        # In KiCad 8/9/10 .kicad_pcb files, B.Cu pads have local coordinates already mirrored
        # in Y when rotated by rot: standard rotation matrix with +rot CCW in Y-down space
        # maps (lx, ly) -> (lx*cos + ly*sin, -lx*sin + ly*cos).
        rad = math.radians(self.rot)
        c, s = math.cos(rad), math.sin(rad)
        wx = self.x + pad.lx * c + pad.ly * s
        wy = self.y - pad.lx * s + pad.ly * c
        return wx, wy

    def pad_bbox_world(self) -> tuple[float, float, float, float] | None:
        if not self.pads:
            return None
        xs: list[float] = []
        ys: list[float] = []
        for p in self.pads:
            wx, wy = self.pad_world_xy(p)
            xs.append(wx)
            ys.append(wy)
        return min(xs), max(xs), min(ys), max(ys)

    def pad_span_local(self) -> tuple[float, float]:
        if not self.pads:
            return 0.0, 0.0
        xs = [p.lx for p in self.pads]
        ys = [p.ly for p in self.pads]
        return max(xs) - min(xs), max(ys) - min(ys)


def _tokenize_sexpr(text: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch in "()":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            j = i + 1
            buf: list[str] = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    j += 1
                    break
                else:
                    buf.append(text[j])
                    j += 1
            tokens.append('"' + "".join(buf) + '"')
            i = j
        else:
            j = i
            while j < n and text[j] not in " \t\r\n()":
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _parse_sexpr_list(tokens: list[str], idx: int) -> tuple[list[Any], int]:
    assert tokens[idx] == "("
    idx += 1
    out: list[Any] = []
    while idx < len(tokens) and tokens[idx] != ")":
        if tokens[idx] == "(":
            sub, idx = _parse_sexpr_list(tokens, idx)
            out.append(sub)
        else:
            tok = tokens[idx]
            if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
                out.append(tok[1:-1])
            else:
                out.append(tok)
            idx += 1
    return out, idx + 1


def footprint_blocks(text: str) -> Iterator[str]:
    """Each top-level (footprint ...) block of a board, without building a full board AST for tracks."""
    pos = 0
    marker = "(footprint "
    while True:
        start = text.find(marker, pos)
        if start == -1:
            break
        depth = 0
        in_str = False
        i = start
        n = len(text)
        while i < n:
            ch = text[i]
            if in_str:
                if ch == "\\":
                    i += 2
                    continue
                if ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
            i += 1
        yield text[start:i]
        pos = i


def parse_kicad_pcb_footprints(pcb_path: Path) -> dict[str, FootprintInfo]:
    """Extract all footprints, positions, angles, layers, and pad geometry from a .kicad_pcb file."""
    fps: dict[str, FootprintInfo] = {}
    for block in footprint_blocks(pcb_path.read_text(encoding="utf-8")):
        tokens = _tokenize_sexpr(block)
        node, _ = _parse_sexpr_list(tokens, 0)
        lib_id = str(node[1]) if len(node) > 1 else ""
        ref = ""
        layer = "Top"
        fx, fy, frot = 0.0, 0.0, 0.0
        pads: list[PadInfo] = []
        for child in node[2:]:
            if not isinstance(child, list) or not child:
                continue
            tag = child[0]
            if tag == "layer" and len(child) >= 2:
                layer = "Bottom" if child[1] == "B.Cu" else "Top"
            elif tag == "at" and len(child) >= 3:
                fx = float(child[1])
                fy = float(child[2])
                frot = float(child[3]) if len(child) >= 4 else 0.0
            elif tag == "property" and len(child) >= 3 and child[1] == "Reference":
                ref = str(child[2])
            elif tag == "fp_text" and len(child) >= 3 and child[1] == "reference":
                ref = str(child[2])
            elif tag == "pad" and len(child) >= 4:
                pnum = str(child[1])
                lx, ly, sx, sy = 0.0, 0.0, 0.0, 0.0
                net = ""
                for sub in child[3:]:
                    if isinstance(sub, list) and sub:
                        if sub[0] == "at" and len(sub) >= 3:
                            lx, ly = float(sub[1]), float(sub[2])
                        elif sub[0] == "size" and len(sub) >= 3:
                            sx, sy = float(sub[1]), float(sub[2])
                        elif sub[0] == "net" and len(sub) >= 2:
                            net = str(sub[-1])  # (net "GND") or, before KiCad 10, (net 1 "GND")
                pads.append(PadInfo(number=pnum, lx=lx, ly=ly, sx=sx, sy=sy, net=net))
        if ref:
            fps[ref] = FootprintInfo(
                ref=ref,
                lib_id=lib_id,
                layer=layer,
                x=fx,
                y=fy,
                rot=frot,
                pads=tuple(pads),
                has_cutout="np_thru_hole" in tokens or '"Edge.Cuts"' in tokens,
            )
    return fps


# Empirically verified JLCPCB native (0-degree Top-view / 0-degree mirrored-Bottom-view)
# Pin-1 unit direction vector in screen Y-down coords (+X right, +Y down).
# Keyed by LCSC part number: (pin1_names, native_dx, native_dy, description)
# Note: In JLCPCB's mirrored Bottom view, horizontal axis is inverted (x_screen = -x_kicad),
# while Y-down is preserved (y_screen = +y_kicad), and CPL Rotation rotates CCW in screen coords.
JLC_NATIVE_PIN1_BY_LCSC: dict[str, tuple[tuple[str, ...], float, float, str]] = {
    # SOIC-8 / HSOIC-8 / MSOP-8 (Pin 1 = bottom-left at JLC rot=0)
    "C3234095": (("1",), -0.707, +0.707, "TJA1462AT SOIC-8"),
    "C194371":  (("1",), -0.707, +0.707, "TJA1027T SOIC-8"),
    "C235992":  (("1",), -0.707, +0.707, "NCV7356 SOIC-8"),
    "C524806":  (("1",), -0.707, +0.707, "TPS54360B HSOIC-8"),
    "C181239":  (("1",), -0.707, +0.707, "TPS7A1633 MSOP-8"),
    "C41355205": (("1",), -0.707, +0.707, "SP60P11P8 SOP-8L"),
    # SOT-23 (JLC 0 deg: 2 pins right, 1 pin left, Pin 1 = bottom-right)
    "C78284":   (("1",), +0.707, +0.707, "BSS138 SOT-23"),
    "C8545":    (("1",), +0.707, +0.707, "2N7002 Basic SOT-23"),
    "C15127":   (("1",), +0.707, +0.707, "AO3401A SOT-23"),
    "C431496":  (("1",), +0.707, +0.707, "SI2309 -60V P-MOSFET SOT-23"),
    "C37704":   (("1",), +0.707, +0.707, "BAT54C SOT-23"),
    "C181201":  (("1",), +0.707, +0.707, "BAT54S SOT-23"),
    "C75176":   (("1",), +0.707, +0.707, "PESD2CAN SOT-23"),
    # SOT-23-5 / SOT-23-6 (JLC 0 deg: Pin 1 = bottom-left)
    "C51118":   (("1",), -0.707, +0.707, "AP2112K-3.3 SOT-23-5"),
    # C78988 was listed bottom-left until 2026-12-27; JLC's own land pattern has Pin 1 bottom-right.
    "C78988":   (("1",), +0.707, +0.707, "SY8089AAAC 2A Buck SOT-23-5 (Pin1 BR at JLC rot=0)"),
    "C7519":    (("1",), -0.707, +0.707, "USBLC6-2SC6 SOT-23-6"),
    # Diodes SMA / SOD-123 (JLC 0 deg: Pin 1 Cathode = left, Pin 2 Anode = right)
    "C2099":    (("1",), -1.0, 0.0, "1N4148W SOD-123"),
    "C81598":   (("1",), -1.0, 0.0, "1N4148W Basic SOD-123"),
    "C12826":   (("1",), -1.0, 0.0, "BZT52C12 Basic SOD-123"),
    "C43491":   (("1",), -1.0, 0.0, "BZT52C12 SOD-123"),
    "C8598":    (("1",), -1.0, 0.0, "B5819W Basic SOD-123"),
    "C65009":   (("1",), -1.0, 0.0, "SS56 SMA"),
    # Special / multi-pin packages verified against JLCPCB 3D placement viewer
    "C2982926": (("A1", "1"), -0.707, +0.707, "Omron G6K-2F-Y (horizontal at JLC rot=0, A1 BL)"),
    "C9363":    (("1",), -0.707, -0.707, "Pulse HX1188NLT (vertical at JLC rot=0, Pin1 TL)"),
    "C621425":  (("1",), -0.707, +0.707, "LAN8742AI VQFN-24 (Pin1 BL at JLC rot=0)"),
    "C2832662": (("1",), -0.707, +0.707, "MD25Q128SIG SOIC-8-208mil (Pin1 BL at JLC rot=0)"),
    "C485688":  (("1",), +0.821, +0.570, "AOD2544 TO-252 (Pin1 BR at JLC rot=0)"),
    "C97522":   (("1",), -0.707, +0.707, "W25Q256JVEIQ WSON-8 8x6 (vertical Pin1 BL at JLC rot=0)"),
    "C97521":   (("1",), -0.707, +0.707, "W25Q128JVSIQ Basic SOIC-8-208mil (Pin1 BL at JLC rot=0)"),
    "C471870":  (("1",), -0.707, +0.707, "TS3A24159DRCR VSON-10 (Pin1 BL at JLC rot=0)"),
    "C11355":   (("1",), -0.707, +0.707, "onsemi FSUSB42MUX MSOP-10 USB 2.0 Switch (Pin1 BL at JLC rot=0)"),
    "C2906272": (("1",), +0.781, +0.625, "SHOU HAN 1.0-6P WT JST-SH 6P Horizontal (Pin1 BR at JLC rot=0)"),
}

# Physical package sanity rules: (min_pads, min_major_span_mm, max_major_span_mm, label)
PACKAGE_SANITY_BY_LCSC: dict[str, tuple[int, float, float, str]] = {
    "C2990549": (2, 13.0, 17.0, "SM8S24CA DO-218AB (real pad span ~14.5 mm)"),
    "C284111":  (2, 6.0, 8.0, "5.0SMDJ24CA SMC/DO-214AB (pad span ~6.8 mm)"),
    "C3720939": (2, 6.0, 8.0, "5.0SMDJ24CA SMC/DO-214AB (pad span ~6.8 mm)"),
    "C318884":  (4, 5.5, 7.2, "XKB TS-1187A 4-pad SMD tactile switch"),
    "C97522":   (8, 7.0, 8.2, "W25Q256JVEIQ WSON-8 8x6mm (pad span 7.5 mm, not 6x5)"),
    "C97521":   (8, 6.8, 7.6, "W25Q128JVSIQ Basic SOIC-8-208mil (pad span ~7.18 mm)"),
    "C11355":   (10, 3.8, 4.6, "onsemi FSUSB42MUX MSOP-10 USB 2.0 Switch (10 pads)"),
    "C2906272": (8, 7.2, 8.0, "SHOU HAN 1.0-6P WT JST-SH 6P Horizontal (6 signal + 2 MP)"),
    "C165948":  (16, 7.5, 9.8, "HRO TYPE-C-31-M-12 16-pin + 4-shield USB-C"),
    "C2982926": (8, 7.0, 8.5, "Omron G6K-2F-Y 8-pad DPDT relay"),
    "C9363":    (16, 8.4, 10.0, "Pulse HX1188NLT 16-pin DoIP magnetics"),
    "C730142":  (100, 15.0, 16.5, "STM32H723VGT6 LQFP-100 (100 pads)"),
    "C2913206": (65, 14.0, 15.5, "ESP32-S3-MINI-1-N8 65-pad LGA (must model all 65 pads incl. thermal array)"),
    "C78988":   (5, 2.3, 3.3, "SY8089AAAC 2A Buck SOT-23-5 (5 pads)"),
    "C94598":   (2, 2.0, 6.0, "MLT-5020 5x5 mm SMD buzzer (pads within 2.5 mm of centre)"),
}

# Parts that sit in a hole in the board and cannot be soldered to a flat footprint.
NEEDS_BOARD_CUTOUT_BY_LCSC: dict[str, str] = {
    "C22371519": "WS2812B-MINI-V3J: straight leads; EasyEDA footprint has a board cut-out "
                 "(found in esp-measurement-platform and knx-dali-gateway, 2026-12-27)",
}

# Pads 1..N run counter-clockwise seen from the component side (value: pad order).
CCW_PADS_BY_LCSC: dict[str, tuple[str, ...]] = {
    "C22371519": ("1", "2", "3", "4"),  # WS2812B-MINI-V3J
}

# 2-pad chip packages: allowed pad centre-to-centre span in mm (reflow and hand-solder lands).
CHIP_SPAN_MM: dict[str, tuple[float, float]] = {
    "0402": (0.8, 1.3), "0603": (1.3, 2.0), "0805": (1.6, 2.5), "1206": (2.6, 3.6), "1210": (2.6, 3.6),
    "1812": (3.8, 5.0), "2010": (4.3, 5.4), "2512": (5.5, 7.0),
}


PARTS_DIR = Path(__file__).resolve().parent.parent / "parts"
PAD_TOLERANCE_MM = 0.3


def load_part(lcsc: str) -> dict[str, Any] | None:
    """Library record of a part, or None. It counts only with JLC's own pads and a datasheet pinout.

    An unpolarised two-terminal part needs no pinout, but its record must say so (datasheet.not_needed).
    """
    path = PARTS_DIR / f"{lcsc}.json"
    if not re.fullmatch(r"C\d+", lcsc) or not path.is_file():
        return None
    part = json.loads(path.read_text(encoding="utf-8"))
    jlc, sheet = part["jlc"], part["datasheet"]
    symmetric = sheet.get("not_needed") and not part["polarised"] and len({p[0] for p in jlc["pads"]}) == 2
    return part if (jlc.get("preview_date") or jlc.get("library_date")) and (sheet.get("pages") or symmetric) else None


def _centred(pads: list[tuple[str, float, float]]) -> dict[str, list[tuple[float, float]]]:
    """Positions of each pin's pads, relative to the middle of all pins."""
    by_number: dict[str, list[tuple[float, float]]] = {}
    for n, x, y in pads:
        by_number.setdefault(n, []).append((x, y))
    mean = {n: (sum(x for x, _ in v) / len(v), sum(y for _, y in v) / len(v)) for n, v in by_number.items()}
    cx = (min(x for x, _ in mean.values()) + max(x for x, _ in mean.values())) / 2
    cy = (min(y for _, y in mean.values()) + max(y for _, y in mean.values())) / 2
    return {n: [(x - cx, y - cy) for x, y in v] for n, v in by_number.items()}


def _distance(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> float:
    """Worst distance between two sets of pads of one pin; the middles if one side splits the pin differently."""
    if len(a) != len(b):
        a, b = ([(sum(x for x, _ in s) / len(s), sum(y for _, y in s) / len(s))] for s in (a, b))
    return max(min(math.dist(p, q) for q in t) for s, t in ((a, b), (b, a)) for p in s)


def _pad_errors(fp: FootprintInfo, cpl_rot: float, part: dict[str, Any]) -> list[str]:
    """Pads of the real board that do not lie under the same pin of the part as JLC will place it."""
    name = fp.lib_id.split(":")[-1]
    pin_of = part.get("pad_to_pin", {}).get(name, {})  # null: a pad the part has no lead for
    joined = part.get("joined", {})  # pins that are one terminal inside the part
    tolerance = part.get("pad_tolerance_mm", {}).get(name, PAD_TOLERANCE_MM)
    view = -1 if fp.layer == "Bottom" else 1  # JLC's bottom view is mirrored in X
    world = [(pin_of.get(p.number, p.number), *fp.pad_world_xy(p)) for p in fp.pads if p.number]
    world = [(joined.get(n, n), x, y) for n, x, y in world if n]
    if not world:
        return ["footprint has no numbered pads"]
    ours = _centred([(n, view * x, y) for n, x, y in world])
    jlc = _centred([(joined.get(n, n), *_rotate_ccw_ydown(x, y, cpl_rot)) for n, x, y in part["jlc"]["pads"]])
    if set(ours) != set(jlc):
        return [f"pins {sorted(set(ours) ^ set(jlc))} exist on only one of our footprint and JLC's"]

    def off(sign: int) -> list[str]:
        dist = {n: _distance(v, [(sign * x, sign * y) for x, y in jlc[n]]) for n, v in ours.items()}
        return [f"pin {n} ({part['pins'].get(n, '?')}) is {d:.2f} mm off" for n, d in sorted(dist.items()) if d > tolerance]

    errors = off(1)
    return [] if errors and not part["polarised"] and not off(-1) else errors


def _is_checked_chip(ref: str, fp: FootprintInfo) -> bool:
    """Unpolarised 2-pad chip part on a standard size whose copper has that size."""
    name = fp.lib_id.split(":")[-1]
    size = re.match(r"(?:R|C|L|FB|Fuse|F)_(\d{4})(?!\d)", name)
    if not re.match(r"(?:R|C|L|FB|F)\d", ref) or not size or size.group(1) not in CHIP_SPAN_MM or len(fp.pads) != 2:
        return False
    lo, hi = CHIP_SPAN_MM[size.group(1)]
    return lo <= max(fp.pad_span_local()) <= hi


def _pads_run_ccw(fp: FootprintInfo, order: tuple[str, ...]) -> bool | None:
    """Winding seen from the component side; None if a pad is missing. File coords are Y-down."""
    by_number = {p.number: (p.lx, -p.ly) for p in fp.pads}
    if any(n not in by_number for n in order):
        return None
    pts = [by_number[n] for n in order]
    area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))
    return (area > 0) != (fp.layer == "Bottom")  # KiCad stores B.Cu pads already mirrored


def _parse_mm(val: str) -> float:
    return float(re.sub(r"mm$", "", val.strip(), flags=re.IGNORECASE))


def _load_bom(bom_path: Path) -> tuple[dict[str, tuple[str, str, str]], dict[str, int]]:
    """Return (ref -> (comment, footprint, lcsc), lcsc -> bom_row_count)."""
    out: dict[str, tuple[str, str, str]] = {}
    lcsc_rows: dict[str, int] = {}
    with bom_path.open("r", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            lcsc = (row.get("LCSC Part #") or row.get("LCSC") or "").strip()
            comment = (row.get("Comment") or row.get("Value") or "").strip()
            fp = (row.get("Footprint") or "").strip()
            if lcsc:
                lcsc_rows[lcsc] = lcsc_rows.get(lcsc, 0) + 1
            for ref in (row.get("Designator") or "").split(","):
                r = ref.strip()
                if r:
                    out[r] = (comment, fp, lcsc)
    return out, lcsc_rows


def _load_cpl(cpl_path: Path) -> dict[str, tuple[float, float, str, float]]:
    """Return ref -> (mid_x_mm, mid_y_mm, layer, rot_deg)."""
    out: dict[str, tuple[float, float, str, float]] = {}
    with cpl_path.open("r", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            ref = (row.get("Designator") or "").strip()
            if not ref:
                continue
            mx = _parse_mm(row["Mid X"])
            my = _parse_mm(row["Mid Y"])
            layer = row["Layer"].strip()
            rot = float(row["Rotation"].strip()) % 360.0
            out[ref] = (mx, my, layer, rot)
    return out


def _rotate_ccw_ydown(dx: float, dy: float, deg: float) -> tuple[float, float]:
    """Rotate (dx, dy) counter-clockwise by deg in Y-down screen coordinates."""
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return dx * c + dy * s, -dx * s + dy * c


def audit_jlc_release(
    pcb_path: Path,
    bom_path: Path,
    cpl_path: Path,
    *,
    centroid_tol_mm: float = 1.0,
) -> dict[str, Any]:
    fps = parse_kicad_pcb_footprints(pcb_path)
    bom, lcsc_rows = _load_bom(bom_path)
    cpl = _load_cpl(cpl_path)

    findings: list[dict[str, str]] = []
    unchecked: dict[str, dict[str, Any]] = {}
    fully_checked = 0

    # 0. Duplicate LCSC part number split across multiple BOM rows (triggers JLCPCB matching warnings)
    for lcsc, cnt in sorted(lcsc_rows.items()):
        if cnt > 1:
            findings.append({
                "severity": "FAIL",
                "ref": lcsc,
                "check": "duplicate_lcsc_bom_row",
                "detail": f"LCSC {lcsc} appears on {cnt} separate BOM lines — group BOM strictly by LCSC Part #",
            })

    # 1. BOM <-> CPL parity
    bom_only = sorted(set(bom) - set(cpl))
    cpl_only = sorted(set(cpl) - set(bom))
    if bom_only:
        findings.append({"severity": "FAIL", "ref": ",".join(bom_only[:8]), "check": "bom_cpl_parity", "detail": f"{len(bom_only)} BOM part(s) missing from CPL"})
    if cpl_only:
        findings.append({"severity": "FAIL", "ref": ",".join(cpl_only[:8]), "check": "bom_cpl_parity", "detail": f"{len(cpl_only)} CPL part(s) missing from BOM"})

    bottom_untransformed = 0
    bottom_total_180 = 0

    for ref in sorted(set(bom) & set(cpl)):
        comment, bom_fp, lcsc = bom[ref]
        cpl_x, cpl_y, cpl_layer, cpl_rot = cpl[ref]
        if not lcsc:
            findings.append({"severity": "FAIL", "ref": ref, "check": "missing_lcsc", "detail": f"Empty LCSC part number for {comment}"})
        fp = fps.get(ref)
        if fp is None:
            findings.append({"severity": "FAIL", "ref": ref, "check": "missing_footprint", "detail": "Not found in .kicad_pcb"})
            continue

        # 2. Layer match
        if fp.layer != cpl_layer:
            findings.append({"severity": "FAIL", "ref": ref, "check": "layer_mismatch", "detail": f"PCB is {fp.layer}, CPL says {cpl_layer}"})

        # Coverage: what this script has no reference for must be visible and must block
        missing = []
        part = load_part(lcsc)
        if part:
            errors = _pad_errors(fp, cpl_rot, part)
            if errors:
                findings.append({"severity": "FAIL", "ref": ref, "check": "pad_positions",
                                 "detail": f"{lcsc} ({part['part']}, {fp.layer}) at CPL rot={cpl_rot:.0f} deg on {fp.lib_id}: {'; '.join(errors)}"})
        elif not _is_checked_chip(ref, fp):
            if lcsc not in PACKAGE_SANITY_BY_LCSC:
                missing.append("footprint size")
            if lcsc not in JLC_NATIVE_PIN1_BY_LCSC:
                missing.append("orientation")
            elif not any(p.number in JLC_NATIVE_PIN1_BY_LCSC[lcsc][0] for p in fp.pads):
                missing.append("orientation (footprint has no Pin-1 pad)")
        if missing:
            entry = unchecked.setdefault(f"{lcsc}|{fp.lib_id}", {
                "lcsc": lcsc, "comment": comment, "footprint": fp.lib_id, "refs": [], "missing": missing})
            entry["refs"].append(ref)
        else:
            fully_checked += 1

        if lcsc in NEEDS_BOARD_CUTOUT_BY_LCSC and not fp.has_cutout:
            findings.append({"severity": "FAIL", "ref": ref, "check": "missing_board_cutout",
                             "detail": f"{lcsc} ({NEEDS_BOARD_CUTOUT_BY_LCSC[lcsc]}): footprint {fp.lib_id} has none"})
        if lcsc in CCW_PADS_BY_LCSC and _pads_run_ccw(fp, CCW_PADS_BY_LCSC[lcsc]) is not True:
            findings.append({"severity": "FAIL", "ref": ref, "check": "mirrored_footprint",
                             "detail": f"{lcsc}: pads {'-'.join(CCW_PADS_BY_LCSC[lcsc])} must run counter-clockwise from the component side in {fp.lib_id}"})

        # 3. Detect classic KiCad B.Cu raw-180 bug on un-offset parts (resistors/caps/ICs with rot=180 in KiCad)
        if fp.layer == "Bottom" and abs((fp.rot % 360.0) - 180.0) < 1.0 and lcsc not in JLC_NATIVE_PIN1_BY_LCSC:
            bottom_total_180 += 1
            if abs((cpl_rot % 360.0) - 180.0) < 1.0:
                bottom_untransformed += 1

        # 4. Physical pad count & span sanity check
        if lcsc in PACKAGE_SANITY_BY_LCSC:
            min_pads, min_span, max_span, desc = PACKAGE_SANITY_BY_LCSC[lcsc]
            span_x, span_y = fp.pad_span_local()
            major = max(span_x, span_y)
            if len(fp.pads) < min_pads:
                findings.append({
                    "severity": "FAIL",
                    "ref": ref,
                    "check": "pad_count",
                    "detail": f"{lcsc} ({desc}): footprint has {len(fp.pads)} pads, requires >= {min_pads}",
                })
            elif not (min_span <= major <= max_span):
                findings.append({
                    "severity": "FAIL",
                    "ref": ref,
                    "check": "package_span",
                    "detail": f"{lcsc} ({desc}): copper pad span is {major:.2f} mm, expected [{min_span:.1f}..{max_span:.1f}] mm",
                })

        # 5. Centroid vs actual copper pad bbox midpoint check (catches edge-origin USB-C etc.)
        bbox = fp.pad_bbox_world()
        if bbox is not None:
            pad_cx = (bbox[0] + bbox[1]) / 2.0
            pad_cy = (bbox[2] + bbox[3]) / 2.0
            # Gerber/CPL Y is negated KiCad Y (Y-up vs Y-down)
            cpl_y_kicad = -cpl_y
            dist = math.hypot(cpl_x - pad_cx, cpl_y_kicad - pad_cy)
            if dist > centroid_tol_mm:
                findings.append({
                    "severity": "FAIL",
                    "ref": ref,
                    "check": "centroid_offset",
                    "detail": (
                        f"CPL ({cpl_x:.2f}, {cpl_y:.2f}) deviates {dist:.2f} mm from copper pad centroid "
                        f"({pad_cx:.2f}, {-pad_cy:.2f}) — check non-centered footprint origin (e.g. USB-C)"
                    ),
                })

        # 6. Empirically verified JLCPCB Pin-1 orientation vector check (works on BOTH Top & Bottom!)
        if lcsc in JLC_NATIVE_PIN1_BY_LCSC:
            p1_names, ndx, ndy, desc = JLC_NATIVE_PIN1_BY_LCSC[lcsc]
            p1 = next((p for p in fp.pads if p.number in p1_names), None)
            if p1 is not None:
                p1_wx, p1_wy = fp.pad_world_xy(p1)
                # Vector from footprint origin to actual copper Pad 1 in screen view (Y-down):
                # For Bottom layer, JLCPCB's Bottom viewer mirrors X (x_view = -x_world).
                vx_pcb = (fp.x - p1_wx) if fp.layer == "Bottom" else (p1_wx - fp.x)
                vy_pcb = p1_wy - fp.y
                vlen = math.hypot(vx_pcb, vy_pcb)
                if vlen > 0.1:
                    ux_pcb, uy_pcb = vx_pcb / vlen, vy_pcb / vlen
                    ux_jlc, uy_jlc = _rotate_ccw_ydown(ndx, ndy, cpl_rot)
                    cos_sim = ux_pcb * ux_jlc + uy_pcb * uy_jlc
                    if cos_sim < 0.5:  # > 60 deg error (catches 90 deg and 180 deg mismatches cleanly)
                        angle_err = math.degrees(math.acos(max(-1.0, min(1.0, cos_sim))))
                        findings.append({
                            "severity": "FAIL",
                            "ref": ref,
                            "check": "pin1_orientation",
                            "detail": (
                                f"{lcsc} ({desc}, {fp.layer}): CPL rot={cpl_rot:.0f} deg puts JLC Pin-1 "
                                f"{angle_err:.0f} deg off PCB Pad {p1.number} "
                                f"(PCB vec=({ux_pcb:+.2f},{uy_pcb:+.2f}) vs JLC vec=({ux_jlc:+.2f},{uy_jlc:+.2f}))"
                            ),
                        })

    if bottom_total_180 >= 3 and bottom_untransformed >= max(3, int(0.6 * bottom_total_180)):
        findings.append({
            "severity": "FAIL",
            "ref": "B.Cu",
            "check": "bottom_180_flip_bug",
            "detail": (
                f"{bottom_untransformed}/{bottom_total_180} unrotated B.Cu parts have CPL Rotation=180 "
                f"(raw KiCad Flip() angle). Apply (180 - kicad_rot) % 360 for Bottom parts in CPL export!"
            ),
        })

    fails = [f for f in findings if f["severity"] == "FAIL"]
    return {
        "verdict": "FAIL" if fails else "NOT CHECKED" if unchecked or not fully_checked else "PASS",
        "total_parts": len(set(bom) | set(cpl)),
        "checked_parts": fully_checked,
        "not_checked_parts": sum(len(u["refs"]) for u in unchecked.values()),
        "fail_count": len(fails),
        "not_checked": list(unchecked.values()),
        "findings": findings,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Audit KiCad PCB + JLCPCB BOM/CPL for footprint, centroid, and rotation bugs.")
    parser.add_argument("pcb", type=Path, help="Path to .kicad_pcb")
    parser.add_argument("bom", type=Path, help="Path to JLCPCB BOM CSV")
    parser.add_argument("cpl", type=Path, help="Path to JLCPCB CPL CSV")
    parser.add_argument("--centroid-tol", type=float, default=1.0, help="Max allowed CPL-to-pad-centroid distance in mm (default 1.0)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")
    args = parser.parse_args(argv)

    result = audit_jlc_release(args.pcb, args.bom, args.cpl, centroid_tol_mm=args.centroid_tol)
    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(f"# JLCPCB PCBA & CPL Audit — Verdict: `{result['verdict']}` ({result['fail_count']} FAILs, "
              f"{result['checked_parts']}/{result['total_parts']} parts fully checked, {result['not_checked_parts']} NOT CHECKED)")
        for f in result["findings"]:
            print(f"- [{f['severity']}] {f['ref']} ({f['check']}): {f['detail']}")
        for u in result["not_checked"]:
            print(f"- [NOT CHECKED] {','.join(u['refs'])} {u['lcsc']} {u['comment']} on {u['footprint']}: no reference for {', '.join(u['missing'])}")
    return {"PASS": 0, "FAIL": 1}.get(result["verdict"], 3)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
