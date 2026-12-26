"""Tests for scripts/panel_audit.py using synthetic KiCad PCB panels."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("panel_audit", PLUGIN_ROOT / "scripts" / "panel_audit.py")
assert SPEC is not None and SPEC.loader is not None
panel_audit = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = panel_audit
SPEC.loader.exec_module(panel_audit)


def panel_with_holes(spacing: float = 0.85, count: int = 5, rotation: float = 0.0, drill: float = 0.5) -> str:
    pads = []
    for index in range(count):
        pads.append(
            f'(pad "" np_thru_hole circle (at {index * spacing:.3f} 0) '
            f'(size {drill} {drill}) (drill {drill}) (layers "*.Cu" "*.Mask"))'
        )
    fiducials = "\n".join(
        f'(footprint "Fiducial:Fiducial_1mm" (layer "F.Cu") (at {10 + i * 5} 75) '
        f'(property "Reference" "FID{i}") (pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask")))'
        for i in range(1, 4)
    )
    return f'''(kicad_pcb (version 20250101) (generator "test")
  (gr_line (start 0 0) (end 80 0) (layer "Edge.Cuts"))
  (gr_line (start 80 0) (end 80 80) (layer "Edge.Cuts"))
  (gr_line (start 80 80) (end 0 80) (layer "Edge.Cuts"))
  (gr_line (start 0 80) (end 0 0) (layer "Edge.Cuts"))
  (footprint "MouseBites:row" (layer "F.Cu") (at 10 10 {rotation}) (property "Reference" "MB1") {''.join(pads)})
  (footprint "MountingHole:hole" (layer "F.Cu") (at 5 5) (property "Reference" "H1")
    (pad "" np_thru_hole circle (at 0 0) (size 2.2 2.2) (drill 2.0) (layers "*.Cu" "*.Mask")))
  {fiducials}
)'''


def write_panel(tmp: Path, text: str) -> Path:
    path = tmp / "panel.kicad_pcb"
    path.write_text(text, encoding="utf-8")
    return path


class TestPanelAudit(unittest.TestCase):
    def run_audit(self, text: str) -> tuple[str, list[str], bool]:
        with tempfile.TemporaryDirectory() as directory:
            return panel_audit.audit(write_panel(Path(directory), text))

    def test_tenth_mm_gap_fails(self) -> None:
        status, lines, failed = self.run_audit(panel_with_holes(spacing=0.6, count=5))
        self.assertEqual(status, "FAIL")
        self.assertTrue(failed)
        self.assertIn("min edge gap 0.10 mm", "\n".join(lines))

    def test_035_mm_gap_with_five_holes_passes(self) -> None:
        status, lines, failed = self.run_audit(panel_with_holes(spacing=0.85, count=5))
        self.assertEqual(status, "PASS")
        self.assertFalse(failed)
        self.assertIn("5 holes, min edge gap 0.35 mm - PASS", "\n".join(lines))

    def test_four_hole_row_fails(self) -> None:
        status, lines, failed = self.run_audit(panel_with_holes(spacing=0.85, count=4))
        self.assertEqual(status, "FAIL")
        self.assertTrue(failed)
        self.assertIn("4 holes < 5", "\n".join(lines))

    def test_rotated_footprint_hole_positions(self) -> None:
        status, lines, failed = self.run_audit(panel_with_holes(spacing=0.85, count=5, rotation=90.0))
        self.assertEqual(status, "PASS")
        self.assertFalse(failed)
        self.assertIn("vertical at x=10.00 mm", "\n".join(lines))

    def test_parallel_rows_do_not_create_cross_intersection_rows(self) -> None:
        pads = []
        for x in (0.0, 1.7):
            for tab_y in (0.0, 20.0):
                for index in range(4):
                    pads.append(
                        f'(pad "" np_thru_hole circle (at {x:.3f} {tab_y + index * 0.6:.3f}) '
                        f'(size 0.5 0.5) (drill 0.5) (layers "*.Cu" "*.Mask"))'
                    )
        text = panel_with_holes()
        # Replace the helper's five-hole row with the parallel-row grid.
        start = text.index('(footprint "MouseBites:row"')
        end = text.index('(footprint "MountingHole:hole"', start)
        text = text[:start] + text[start:end].split('(pad "" np_thru_hole circle', 1)[0] + ''.join(pads) + ')' + text[end:]
        status, lines, failed = self.run_audit(text)
        joined = "\n".join(lines)
        self.assertEqual(status, "FAIL")
        self.assertTrue(failed)
        self.assertNotIn("horizontal at", joined)
        self.assertIn("16 candidate NPTH holes in 4 row(s)", joined)
        self.assertIn("4 holes < 5", joined)

    def test_close_independent_rows_on_one_line_are_not_merged(self) -> None:
        pads = []
        for centre_y in (0.0, 5.5):
            for index in range(5):
                pads.append(
                    f'(pad "" np_thru_hole circle (at 0 {centre_y + (index - 2) * 0.95:.3f}) '
                    f'(size 0.6 0.6) (drill 0.6) (layers "*.Cu" "*.Mask"))'
                )
        text = panel_with_holes()
        start = text.index('(footprint "MouseBites:row"')
        end = text.index('(footprint "MountingHole:hole"', start)
        text = text[:start] + text[start:end].split('(pad "" np_thru_hole circle', 1)[0] + ''.join(pads) + ')' + text[end:]
        status, lines, failed = self.run_audit(text)
        joined = "\n".join(lines)
        self.assertEqual(status, "PASS")
        self.assertFalse(failed)
        self.assertIn("10 candidate NPTH holes in 2 row(s)", joined)

    def test_no_mouse_bite_holes_is_not_applicable(self) -> None:
        text = panel_with_holes().replace('(drill 0.5)', '(drill 1.5)').replace('(size 0.5 0.5)', '(size 1.5 1.5)')
        status, lines, failed = self.run_audit(text)
        self.assertEqual(status, "NOT APPLICABLE")
        self.assertFalse(failed)
        self.assertIn("no NPTH holes", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
