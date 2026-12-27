#!/usr/bin/env python3
"""Draft library records from JLCPCB's own footprints, so parts need no upload to learn their rotation.

Runs JLC2KiCadLib (MIT, https://github.com/TousstNicolas/JLC2KiCad_lib) once per LCSC number and writes
OUT/<LCSC>.json with JLC's pads at rotation 0 and JLC's pin names. Existing records are never overwritten.

A draft is not a verified part: jlc_cpl_audit.py keeps reporting NOT CHECKED until the pinout has been read from
the datasheet (see parts/README.md). JLC's pin names are a claim to compare with the datasheet, not evidence.

    pip install JLC2KiCadLib==1.3.2      # in the repo's eda container or a venv; needs network access
    jlc_part_fetch.py C2934829 C22452 [--out parts] [--keep DIR]
    jlc_part_fetch.py --bom path/to/bom_jlc.csv      # every part of a BOM that has no record yet
--keep saves the KiCad footprint and symbol too, as a starting point for a project's own footprint.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

PARTS_DIR = Path(__file__).resolve().parent.parent / "parts"
TOOL = "JLC2KiCadLib"
PAUSE_S = 2.0  # one part at a time: the supplier sites answer bursts with "Too many requests"


def read_footprint(text: str) -> list[tuple[str, float, float]]:
    """Numbered copper pads (mm, Y down), relative to the middle of all of them."""
    pads = [(m[1].strip('"'), float(m[3]), float(m[4])) for m in re.finditer(
        r'\(pad\s+("[^"]*"|\S+)\s+(\w+)\s+\w+\s+\(at\s+([-\d.e]+)\s+([-\d.e]+)', text)
        if m[1].strip('"') and m[2] != "np_thru_hole"]
    if not pads:
        raise ValueError("JLC's footprint has no numbered pads")
    cx, cy = ((min(v) + max(v)) / 2 for v in ([p[1] for p in pads], [p[2] for p in pads]))
    return [(n, round(x - cx, 3) + 0.0, round(y - cy, 3) + 0.0) for n, x, y in pads]


def read_symbol(text: str) -> dict[str, str]:
    return {m[2]: m[1] for m in re.finditer(r'\(name "([^"]*)".*?\(number "([^"]*)"', text, re.S)}


def draft(lcsc: str, folder: Path, today: str) -> dict[str, Any]:
    """Unverified record from one JLC2KiCadLib output folder."""
    footprints = list(folder.glob("footprint/*.kicad_mod"))
    if len(footprints) != 1:
        raise ValueError("JLC has no footprint for this part")
    pads = read_footprint(footprints[0].read_text(encoding="utf-8"))
    symbols = list(folder.glob("symbol/*.kicad_sym"))
    names = read_symbol(symbols[0].read_text(encoding="utf-8")) if symbols else {}
    order = sorted({p[0] for p in pads}, key=lambda n: (not n.isdigit(), int(n) if n.isdigit() else 0, n))
    return {
        "lcsc": lcsc,
        "part": symbols[0].stem if symbols else "",
        "polarised": True,
        "pins": {n: names.get(n, "") for n in order},
        "jlc": {"package": footprints[0].stem, "library_date": today,
                "pads": sorted(([*p] for p in pads), key=lambda p: (order.index(p[0]), p[1], p[2]))},
        "datasheet": {"source": f"https://jlcpcb.com/partdetail/{lcsc}", "sha256": "", "pages": []},
    }


def dump(record: dict[str, Any]) -> str:
    """JSON with one pad per line."""
    text = json.dumps(record, indent=1, ensure_ascii=False)
    return re.sub(r'\[\s+("[^"]+"),\s+(-?[\d.]+),\s+(-?[\d.]+)\s+\]', r"[\1, \2, \3]", text) + "\n"


def fetch(lcsc: str, out: Path, keep: Path | None) -> str:
    target = out / f"{lcsc}.json"
    if target.exists():
        return f"{lcsc}: kept the existing record"
    with tempfile.TemporaryDirectory() as tmp:
        res = subprocess.run([TOOL, lcsc, "-dir", tmp, "-models"], capture_output=True, text=True, check=False, timeout=120)
        try:
            record = draft(lcsc, Path(tmp), datetime.date.today().isoformat())
        except ValueError as exc:
            return f"{lcsc}: FAILED, {exc}\n{(res.stderr or res.stdout).strip()[-300:]}"
        if keep:
            shutil.copytree(tmp, keep / lcsc, dirs_exist_ok=True)
    target.write_text(dump(record), encoding="utf-8")
    return f"{lcsc}: draft written, now read its datasheet"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Draft parts/<LCSC>.json from JLCPCB's own footprints.")
    parser.add_argument("lcsc", nargs="*")
    parser.add_argument("--bom", type=Path, action="append", default=[], help="JLCPCB BOM CSV")
    parser.add_argument("--out", type=Path, default=PARTS_DIR)
    parser.add_argument("--keep", type=Path, help="also save the KiCad footprint and symbol here")
    args = parser.parse_args(argv)

    numbers = set(args.lcsc)
    for bom in args.bom:
        with bom.open(encoding="utf-8") as fh:
            numbers |= {(r.get("LCSC Part #") or r.get("LCSC") or "").strip() for r in csv.DictReader(fh)} - {""}
    if bad := sorted(n for n in numbers if not re.fullmatch(r"C\d+", n)):
        parser.error(f"not LCSC numbers: {', '.join(bad)}")
    if not numbers:
        parser.error("give LCSC numbers or --bom")
    if not shutil.which(TOOL):
        parser.error(f"{TOOL} is missing: pip install JLC2KiCadLib==1.3.2")
    args.out.mkdir(parents=True, exist_ok=True)
    failed = False
    for i, lcsc in enumerate(sorted(numbers)):
        if i:
            time.sleep(PAUSE_S)
        line = fetch(lcsc, args.out, args.keep)
        failed |= "FAILED" in line
        print(line, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
