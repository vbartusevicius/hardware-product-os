"""Replays real released faults: the JLC audit must fail on each one and stay quiet on the corrected parts.

Fixtures are cut verbatim from released .kicad_pcb/BOM/CPL files (project commit in CASES).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
AUDIT = ROOT / "scripts" / "jlc_cpl_audit.py"
FAULTS = ROOT / "tests" / "fixtures" / "known_faults"

sys.path.insert(0, str(ROOT / "scripts"))
import jlc_cpl_audit as audit  # noqa: E402
import jlc_part_fetch as fetcher  # noqa: E402

LED_FAULTS = {(ref, check) for ref in ("D1", "D2", "D3") for check in ("missing_board_cutout", "mirrored_footprint")}
CASES = {
    # cellbridge 3e37056: passed the audit with 0 FAILs
    "cellbridge_base_faulty": {
        ("BZ1", "package_span"), ("LED1", "pad_positions"), ("LED2", "pad_positions"), ("LED3", "pad_positions"),
        ("Q2", "pin1_orientation"), ("U3", "pin1_orientation"), ("U4", "pin1_orientation"),
        ("Q2", "pad_positions"), ("U3", "pad_positions"), ("U4", "pad_positions"),
    },
    "esp_ui_faulty": LED_FAULTS,  # esp-measurement-platform 7748959
    "knx_ui_faulty": LED_FAULTS,  # knx-dali-gateway 8a4d0c2
    "cellbridge_base_fixed": set(),  # a87c1c5
    "esp_ui_fixed": set(),  # 14e2e81
    "knx_ui_fixed": set(),  # a097fda
}


def run(board: Path, bom: Path, cpl: Path) -> tuple[int, dict]:
    res = subprocess.run([sys.executable, str(AUDIT), "--json", str(board), str(bom), str(cpl)],
                         capture_output=True, text=True, check=False)
    return res.returncode, json.loads(res.stdout)


class KnownFaults(unittest.TestCase):
    def test_each_fault_fails_and_each_fix_does_not(self) -> None:
        self.assertEqual({d.name for d in FAULTS.iterdir() if d.is_dir()}, set(CASES))
        for name, expected in CASES.items():
            with self.subTest(name):
                d = FAULTS / name
                code, report = run(d / "board.kicad_pcb", d / "bom.csv", d / "cpl.csv")
                self.assertEqual({(f["ref"], f["check"]) for f in report["findings"]}, expected)
                self.assertEqual(code, 1 if expected else 3 if report["not_checked"] else 0)

    def synthetic(self, lcsc: str, ref: str, lib: str, span: float) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "b").write_text(
                f'(kicad_pcb (footprint "{lib}" (layer "F.Cu") (at 0 0) (property "Reference" "{ref}")'
                f' (pad "1" smd rect (at {-span / 2} 0) (size 1 1)) (pad "2" smd rect (at {span / 2} 0) (size 1 1))))')
            (t / "bom").write_text(f"Comment,Designator,Footprint,LCSC Part #\nx,{ref},{lib},{lcsc}\n")
            (t / "cpl").write_text(f"Designator,Mid X,Mid Y,Layer,Rotation\n{ref},0mm,0mm,Top,0\n")
            return run(t / "b", t / "bom", t / "cpl")

    def test_unknown_parts_block_and_plain_chips_pass(self) -> None:
        for lcsc, ref, lib, span, code in (
            ("C25804", "R1", "Resistor_SMD:R_0603_1608Metric", 1.65, 0),
            ("C25804", "R1", "Resistor_SMD:R_0603_1608Metric", 3.0, 3),  # name says 0603, copper does not
            ("C1", "C1", "Capacitor_SMD:CP_Elec_10x10", 8.0, 3),  # polarised
            ("C1", "U1", "Package_SO:SOIC-8", 5.0, 3),
        ):
            with self.subTest(lib=lib, span=span):
                self.assertEqual(self.synthetic(lcsc, ref, lib, span)[0], code)

    def test_library_parts_pass_only_at_the_rotation_jlc_showed(self) -> None:
        """Every part of a board uploaded to JLC's placement preview (preview.json holds what it showed), both sides, at all four CPL rotations."""
        cal = ROOT / "tests" / "fixtures" / "jlc_preview"
        rows = json.loads((cal / "preview.json").read_text(encoding="utf-8"))
        parts = {r["lcsc"]: json.loads((ROOT / "parts" / f"{r['lcsc']}.json").read_text(encoding="utf-8")) for r in rows}
        rows = [r for r in rows if parts[r["lcsc"]]["datasheet"]["pages"]]
        self.assertEqual({r["side"] for r in rows}, {"Top", "Bottom"})
        for extra in (0, 90, 180, 270):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as tmp:
                cpl = Path(tmp) / "cpl"
                cpl.write_text("Designator,Mid X,Mid Y,Layer,Rotation\n" + "".join(
                    f"{r['ref']},{r['x']}mm,{r['y']}mm,{r['side']},"
                    f"{(r['cpl_rotation'] + r['jlc_preview']['cpl_correction'] + extra) % 360}\n" for r in rows))
                report = run(cal / "board.kicad_pcb", cal / "bom.csv", cpl)[1]
                failed = {f["ref"] for f in report["findings"] if f["check"] == "pad_positions"}
                expected = {r["ref"] for r in rows if extra and (extra != 180 or parts[r["lcsc"]]["polarised"])}
                self.assertEqual(failed, expected)

    def test_every_record_is_consistent(self) -> None:
        for path in sorted((ROOT / "parts").glob("C*.json")):
            with self.subTest(path.stem):
                part = json.loads(path.read_text(encoding="utf-8"))
                pins = {p[0] for p in part["jlc"]["pads"]}
                self.assertEqual(part["lcsc"], path.stem)
                self.assertEqual(set(part["pins"]), pins)
                targets = {t for m in part.get("pad_to_pin", {}).values() for t in m.values() if t}
                joined = part.get("joined", {})
                self.assertLessEqual(targets | set(joined) | set(joined.values()), pins)
                sheet = part["datasheet"]
                if sheet["pages"]:
                    self.assertRegex(sheet["sha256"], r"^[0-9a-f]{64}$")
                else:
                    self.assertTrue(sheet.get("not_needed") or part.get("notes"), "unverified without a reason")

    def test_fields_that_relax_the_check_do_not_hide_a_turned_part(self) -> None:
        def pad(n: str, x: float, y: float) -> audit.PadInfo:
            return audit.PadInfo(n, x, y, 1, 1)
        part = {"polarised": True, "pins": {}, "joined": {"4": "3"}, "pad_tolerance_mm": {"F": 0.5},
                "pad_to_pin": {"F": {"MP": "3", "9": None}},
                "jlc": {"pads": [["1", -1, 1], ["2", 1, 1], ["3", -3, -1], ["4", 3, -1]]}}
        pads = (pad("1", -1, 1.4), pad("2", 1, 1.4), pad("MP", -3, -1), pad("MP", 3, -1), pad("9", 0, 0))
        for name, rot, ok in (("L:F", 0, True), ("L:F", 90, False), ("L:F", 180, False), ("L:G", 0, False)):
            with self.subTest(name=name, rot=rot):
                fp = audit.FootprintInfo("J1", name, "Top", 0, 0, 0, pads)
                self.assertEqual(not audit._pad_errors(fp, rot, part), ok)
        shifted = pads[:3] + (pad("MP", 4, -1),) + pads[4:]
        self.assertTrue(audit._pad_errors(audit.FootprintInfo("J1", "L:F", "Top", 0, 0, 0, shifted), 0, part))

    def test_a_draft_from_jlc_is_not_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "footprint").mkdir()
            (t / "footprint" / "SOT.kicad_mod").write_text(
                '(footprint "SOT" (pad 1 smd rect (at 1 2) (size 1 1)) (pad 2 smd rect (at 3 2) (size 1 1))'
                ' (pad "" np_thru_hole circle (at 9 9) (size 1 1)))')
            record = fetcher.draft("C1", t, "2026-12-27")
            self.assertEqual(record["jlc"]["pads"], [["1", -1.0, 0.0], ["2", 1.0, 0.0]])
            (t / "C1.json").write_text(fetcher.dump(record))
            with mock.patch.object(audit, "PARTS_DIR", t):
                self.assertIsNone(audit.load_part("C1"))
                record["datasheet"]["not_needed"] = "x"  # not enough for a polarised part
                (t / "C1.json").write_text(fetcher.dump(record))
                self.assertIsNone(audit.load_part("C1"))
                record["polarised"] = False
                (t / "C1.json").write_text(fetcher.dump(record))
                self.assertIsNotNone(audit.load_part("C1"))

    def test_empty_release_is_not_a_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "b").write_text("(kicad_pcb)")
            (t / "bom").write_text("Comment,Designator,Footprint,LCSC Part #\n")
            (t / "cpl").write_text("Designator,Mid X,Mid Y,Layer,Rotation\n")
            self.assertEqual(run(t / "b", t / "bom", t / "cpl")[0], 3)


if __name__ == "__main__":
    unittest.main()
