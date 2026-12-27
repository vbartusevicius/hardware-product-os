#!/usr/bin/env python3
"""Build a dummy board that shows, in JLCPCB's placement preview, how JLC orients each part.

Every part jlc_cpl_audit.py reports as NOT CHECKED is copied with its footprint from a released board
and placed at 0 degrees with CPL rotation 0. A "1" on the silkscreen marks our pad 1. Upload the three files
to JLCPCB, compare the body and its index mark with that "1", then stop before the cart: the board is never ordered.

The preview proves rotation and body fit only. It does not prove which function a pin has: use the datasheet.

Run inside an eda container (needs pcbnew and kicad-cli):
    jlc_calibration_board.py OUT --release main.kicad_pcb main_bom_jlc.csv main_cpl_jlc.csv
        [--release ...] [--only C1,C2 (last --release)] [--skip C3] [--repeat C4,C5]
--repeat adds the part at 90 degrees and on the back (0 and 90) to check those conversions as well.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
import zipfile
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jlc_cpl_audit as audit

WIDTH = 95.0  # mm
MARGIN = 5.0
GAP = 3.0
LABEL = 1.0
HEADER = 3.8  # room above a part for its label and a "1"


def mm(x: float, y: float) -> pcbnew.VECTOR2I:
    return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))


def pad_box(fp) -> tuple[float, float, float, float]:
    xs = [pcbnew.ToMM(p.GetPosition().x) for p in fp.Pads() if p.GetNumber()]
    ys = [pcbnew.ToMM(p.GetPosition().y) for p in fp.Pads() if p.GetNumber()]
    return min(xs), min(ys), max(xs), max(ys)


def text(board, value: str, x: float, y: float, bottom: bool) -> None:
    t = pcbnew.PCB_TEXT(board)
    t.SetText(value)
    t.SetPosition(mm(x, y))
    t.SetTextSize(mm(LABEL, LABEL))
    t.SetTextThickness(pcbnew.FromMM(0.15))
    t.SetLayer(pcbnew.B_SilkS if bottom else pcbnew.F_SilkS)
    t.SetMirrored(bottom)
    board.Add(t)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--release", nargs=3, action="append", required=True, metavar=("PCB", "BOM", "CPL"))
    ap.add_argument("--only", default="", help="take only these LCSC numbers from the last --release")
    ap.add_argument("--skip", default="")
    ap.add_argument("--repeat", default="")
    args = ap.parse_args()
    skip, repeat, only = (set(filter(None, s.split(","))) for s in (args.skip, args.repeat, args.only))

    # (lcsc, comment, source board, source ref); the first release that has a part wins
    wanted: dict[str, tuple[str, str, str]] = {}
    sources = {}
    for n, (pcb, bom, cpl) in enumerate(args.release):
        sources[pcb] = pcbnew.LoadBoard(pcb)
        last = n == len(args.release) - 1
        for u in audit.audit_jlc_release(Path(pcb), Path(bom), Path(cpl))["not_checked"]:
            if u["lcsc"] not in skip and not (only and last and u["lcsc"] not in only):
                wanted.setdefault(u["lcsc"], (u["comment"], pcb, u["refs"][0]))
    for name, group in (("--only", only), ("--repeat", repeat)):
        if group - set(wanted):
            ap.error(f"{name} parts not among the unchecked ones: {sorted(group - set(wanted))}")

    jobs = [(c, False, 0) for c in wanted]
    jobs += [(c, bottom, rot) for c in wanted if c in repeat for bottom, rot in ((False, 90), (True, 0), (True, 90))]

    board = pcbnew.CreateEmptyBoard()
    x, y, row = MARGIN, MARGIN, 0.0
    rows = []
    for i, (lcsc, bottom, rot) in enumerate(jobs, 1):
        comment, pcb, src_ref = wanted[lcsc]
        fp = pcbnew.Cast_to_FOOTPRINT(sources[pcb].FindFootprintByReference(src_ref).Duplicate(False))
        ref = f"X{i}"
        board.Add(fp)
        fp.SetLocked(False)
        if fp.IsFlipped():
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
        fp.SetOrientationDegrees(rot)
        if bottom:  # left-right, so that CPL rotation equals rot on this side too
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        fp.SetReference(ref)
        for field in fp.GetFields():
            field.SetVisible(False)
        for pad in fp.Pads():
            pad.SetNetCode(0)
        box = fp.GetBoundingBox(False)
        w, h = pcbnew.ToMM(box.GetWidth()), pcbnew.ToMM(box.GetHeight())
        cell_w = max(w, 12.0) + GAP
        if x + cell_w > WIDTH - MARGIN:
            x, y, row = MARGIN, y + row, 0.0
        centre = box.Centre()
        fp.Move(mm(x + cell_w / 2, y + h / 2 + HEADER) - centre)
        x0, y0, x1, y1 = pad_box(fp)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        text(board, f"{ref} {lcsc}", x + cell_w / 2, y + 0.6, bottom)
        pad1 = next(p for p in fp.Pads() if p.GetNumber() in ("1", "A1"))
        px, py = pcbnew.ToMM(pad1.GetPosition().x), pcbnew.ToMM(pad1.GetPosition().y)
        # the "1" goes outside the pad, on the side the pad is on
        half = pad1.GetBoundingBox()
        dx, dy = px - cx, py - cy
        if abs(dx) >= abs(dy):
            mark = (px + math.copysign(pcbnew.ToMM(half.GetWidth()) / 2 + 0.9, dx), py)
        else:
            mark = (px, py + math.copysign(pcbnew.ToMM(half.GetHeight()) / 2 + 0.9, dy))
        text(board, "1", *mark, bottom)
        kicad_rot = fp.GetOrientationDegrees() % 360
        rows.append({
            "ref": ref, "lcsc": lcsc, "comment": comment, "footprint": str(fp.GetFPID().GetLibItemName()),
            "side": "Bottom" if bottom else "Top", "x": round(cx, 3), "y": round(-cy, 3),
            "cpl_rotation": round((180 - kicad_rot) % 360 if bottom else kicad_rot),
            # as seen from the part's own side
            "our_pad1": [round(-dx if bottom else dx, 3), round(dy, 3)],
            "source": f"{Path(pcb).name}:{src_ref}", "jlc_preview": None, "datasheet_pinout": None,
        })
        x += cell_w
        row = max(row, h + HEADER + 3.0)

    height = y + row + MARGIN - 2
    corners = [(0, 0), (WIDTH, 0), (WIDTH, height), (0, height)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        edge = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        edge.SetStart(mm(*a))
        edge.SetEnd(mm(*b))
        edge.SetLayer(pcbnew.Edge_Cuts)
        edge.SetWidth(pcbnew.FromMM(0.1))
        board.Add(edge)

    args.out.mkdir(parents=True, exist_ok=True)
    pcb_path = args.out / "calibration.kicad_pcb"
    pcbnew.SaveBoard(str(pcb_path), board)
    with (args.out / "calibration_cpl_jlc.csv").open("w", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        out.writerows([r["ref"], f"{r['x']:.3f}mm", f"{r['y']:.3f}mm", r["side"], r["cpl_rotation"]] for r in rows)
    with (args.out / "calibration_bom_jlc.csv").open("w", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for lcsc in wanted:
            group = [r for r in rows if r["lcsc"] == lcsc]
            out.writerow([group[0]["comment"], ",".join(r["ref"] for r in group), group[0]["footprint"], lcsc])
    (args.out / "calibration.json").write_text(json.dumps(rows, indent=1) + "\n")

    gerbers = args.out / "gerbers"
    gerbers.mkdir(exist_ok=True)
    layers = "F.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts"
    for cmd in (["gerbers", "--layers", layers], ["drill", "--format", "excellon"]):
        subprocess.run(["kicad-cli", "pcb", "export", *cmd, "-o", f"{gerbers}/", str(pcb_path)], check=True, capture_output=True)
    with zipfile.ZipFile(args.out / "calibration_gerbers.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(gerbers.iterdir()):
            z.write(f, f.name)
            f.unlink()
    gerbers.rmdir()
    print(f"{len(wanted)} parts, {len(rows)} placements, {WIDTH:.0f} x {height:.1f} mm -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
