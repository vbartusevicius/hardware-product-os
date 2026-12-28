#!/usr/bin/env python3
"""Measure the 3D models of one KiCad board: which are missing, how tall and where they are.

Runs inside the shared `hardware-eda` image, which has KiCad and PyYAML; `board_audit.py`
starts it and judges the result. Prints JSON, all lengths in mm.

    board_3d.py BOARD.kicad_pcb PLAN.yaml PACKAGE_HEIGHTS.yaml     (the YAML files may be missing)
"""

from __future__ import annotations

import itertools
import json
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def multiply(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def matrix(node: dict) -> list[list[float]]:
    if "matrix" in node:
        m = node["matrix"]
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    s, t = node.get("scale", (1, 1, 1)), node.get("translation", (0, 0, 0))
    turn = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[turn[r][c] * s[c] for c in range(3)] + [t[r]] for r in range(3)] + [[0, 0, 0, 1]]


def glb_boxes(data: bytes) -> dict[str, tuple[list[float], list[float]]]:
    """Corners of the box around each named part. glTF: x right, y up, z = KiCad's y, metres."""
    scene = json.loads(data[20:20 + struct.unpack("<I", data[12:16])[0]])
    points: dict[str, list[list[float]]] = {}

    def walk(index: int, above, name: str) -> None:
        node = scene["nodes"][index]
        here = multiply(above, matrix(node))
        name = name or ("" if node.get("name", "").startswith("=>") else node.get("name", ""))
        if "mesh" in node:
            for part in scene["meshes"][node["mesh"]]["primitives"]:
                box = scene["accessors"][part["attributes"]["POSITION"]]
                for corner in itertools.product(*zip(box["min"], box["max"])):
                    points.setdefault(name, []).append([1000 * sum(here[r][c] * (*corner, 1)[c] for c in range(4)) for r in range(3)])
        for child in node.get("children", []):
            walk(child, here, name)

    for root in scene["scenes"][scene.get("scene", 0)]["nodes"]:
        walk(root, [[float(r == c) for c in range(4)] for r in range(4)], "")
    return {name: ([min(a) for a in zip(*p)], [max(a) for a in zip(*p)]) for name, p in points.items()}


def declared(ref: str, footprint: str, plan: dict, packages: dict) -> float | None:
    """The tallest height that the project states for this very part; a `default` is a guess, not a height."""
    own = (plan.get("heights") or {}).get(ref) or (plan.get("footprint_heights") or {}).get(footprint)
    known = [float(h) for h in (own, (packages.get(footprint) or {}).get("body_max")) if h is not None]
    return max(known) if known else None


def main() -> None:
    import pcbnew
    import yaml

    board_path, plan_path, packages_path = map(Path, sys.argv[1:4])
    plan, packages = ((yaml.safe_load(p.read_text()) or {}) if p.is_file() else {} for p in (plan_path, packages_path))
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "board.glb"
        run = subprocess.run(["kicad-cli", "pcb", "export", "glb", "--subst-models", "-o", str(out), str(board_path)],
                             capture_output=True, text=True, check=False)
        log = run.stdout + run.stderr
        if not out.is_file():
            raise SystemExit(f"3D export failed: {log[-500:]}")
        boxes = glb_boxes(out.read_bytes())
    missing: dict[str, list[str]] = {}
    for ref, name in re.findall(r"Could not add 3D model for (\S+)\.\s*\n(?:File not found: (.*))?", log):
        missing.setdefault(ref, []).append(Path(name.strip()).name)

    board = pcbnew.LoadBoard(str(board_path))
    thickness = pcbnew.ToMM(board.GetDesignSettings().GetBoardThickness())
    parts = []
    for fp in board.Footprints():
        ref, name, back = fp.GetReference(), str(fp.GetFPID().GetLibItemName()), fp.IsFlipped()
        if not fp.GetPadCount():
            continue
        part = {"ref": ref, "footprint": name, "side": "back" if back else "front", "models": len(fp.Models()),
                "missing": missing.get(ref, []), "declared": declared(ref, name, plan, packages)}
        if ref in boxes:
            low, high = boxes[ref]
            part["model_height"] = round(-low[1] if back else high[1] - thickness, 2)
            yard = fp.GetCourtyard(pcbnew.B_CrtYd if back else pcbnew.F_CrtYd)
            if yard.OutlineCount():
                box = yard.BBox()
                x0, x1, y0, y1 = (pcbnew.ToMM(v) for v in (box.GetLeft(), box.GetRight(), box.GetTop(), box.GetBottom()))
                part["outside"] = round(max(x0 - low[0], high[0] - x1, y0 - low[2], high[2] - y1), 2)
                part["off_centre"] = round(max(abs(low[0] + high[0] - x0 - x1), abs(low[2] + high[2] - y0 - y1)) / 2, 2)
        parts.append(part)
    limits = plan.get("placement") or {}
    print(json.dumps({"parts": parts, "limits": {s: limits.get(f"{s}_max_height") for s in ("front", "back")}}))


if __name__ == "__main__":
    main()
