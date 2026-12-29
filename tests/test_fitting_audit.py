"""Faults that passed every pad check on the weather station (2026-12-29), and the corrected boards."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import fitting_audit  # noqa: E402

BOARD = '(gr_rect (start 0 0) (end 40 -50) (stroke (width 0.05) (type solid)) (layer "Edge.Cuts"))'
AXES = {"b.U6": {"x": "-x", "y": "+y", "z": "+z"}}


def part(ref: str, layer: str, x: float, y: float, pads: dict[str, tuple[float, float, str]]) -> str:
    return (f'(footprint "L:{ref}" (layer "{layer}") (at {x} {y} 0) (property "Reference" "{ref}")'
            + "".join(f'(pad "{n}" smd rect (at {px} {py}) (size 0.4 0.4) (net "{net}"))' for n, (px, py, net) in pads.items()) + ")")


def track(net: str, x0: float, y0: float, x1: float, y1: float, width: float = 0.3) -> str:
    return f'(segment\n(start {x0} {y0})\n(end {x1} {y1})\n(width {width})\n(layer "F.Cu")\n(net "{net}")\n)'


class TestFitting(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def checks(self, ref: str, lcsc: str, layer: str, rot: float, at: tuple[float, float], *extra: str, axes: dict | None = None) -> dict[str, str]:
        side = "Bottom" if layer == "B.Cu" else "Top"
        pads = {"1": (-1, -1, "GND"), "2": (1, 1, "+3V3")}
        (self.dir / "b.kicad_pcb").write_text(f"(kicad_pcb {BOARD} {part(ref, layer, *at, pads)} {' '.join(extra)})")
        (self.dir / "bom.csv").write_text(f"Comment,Designator,Footprint,LCSC Part #\nx,{ref},f,{lcsc}\n")
        (self.dir / "cpl.csv").write_text(f"Designator,Mid X,Mid Y,Layer,Rotation\n{ref},{at[0]}mm,{at[1]}mm,{side},{rot}\n")
        found = fitting_audit.audit(self.dir / "b.kicad_pcb", self.dir / "bom.csv", self.dir / "cpl.csv", "b", AXES if axes is None else axes, self.dir / "layout_b.yaml")
        return {f.check: f.severity for f in found}

    def test_terminal_with_its_wire_holes_towards_the_board(self) -> None:
        self.assertEqual(self.checks("J1", "C475156", "F.Cu", 180, (8.6, -7)), {"connector_faces_inward": "FAIL"})
        self.assertEqual(self.checks("J1", "C475156", "F.Cu", 0, (8.6, -7)), {})

    def test_cable_connector_inside_the_board_is_only_pointed_out(self) -> None:
        self.assertEqual(self.checks("J1", "C475156", "F.Cu", 180, (20, -15)), {"connector_direction": "WARN"})

    def test_connector_without_a_recorded_side_is_not_checked(self) -> None:
        self.assertEqual(self.checks("J1", "C967633", "F.Cu", 0, (8, -7), axes={"b.J1": {"x": "+x", "y": "+y", "z": "+z"}}),
                         {"connector_direction": "NOT CHECKED"})

    def test_compass_axes_on_each_side_of_the_board(self) -> None:
        self.assertEqual(self.checks("U6", "C404329", "B.Cu", 0, (20, -25)), {})
        self.assertEqual(self.checks("U6", "C404329", "B.Cu", 180, (20, -25)), {"sensor_axes": "FAIL"})
        self.assertEqual(self.checks("U6", "C404329", "F.Cu", 0, (20, -25)), {"sensor_axes": "FAIL"})

    def test_wrong_vertical_axis_alone_is_a_fault(self) -> None:
        down = {"b.U6": {"x": "-x", "y": "+y", "z": "-z"}}
        self.assertEqual(self.checks("U6", "C404329", "B.Cu", 0, (20, -25), axes=down), {"sensor_axes": "FAIL"})

    def test_sensor_the_spec_does_not_mention_is_not_checked(self) -> None:
        self.assertEqual(self.checks("U6", "C404329", "B.Cu", 0, (20, -25), axes={}), {"sensor_axes": "NOT CHECKED"})

    def test_supply_track_behind_the_compass(self) -> None:
        def with_track(net: str, y: float) -> dict[str, str]:
            return self.checks("U6", "C404329", "B.Cu", 0, (20, -25), track(net, 5, y, 35, y))
        self.assertEqual(with_track("+12V_HEAT", -25.0), {"supply_track_at_sensor": "FAIL"})
        self.assertEqual(with_track("+12V_HEAT", -19.0), {})
        self.assertEqual(with_track("I2C_SDA", -25.0), {})
        self.assertEqual(with_track("+3V3", -25.0), {}, "the sensor's own supply has to reach it")

    def test_supply_track_the_router_made_thin(self) -> None:
        (self.dir / "layout_b.yaml").write_text("frame:\n  power_nets: [VIN_PROT, +5V]\n  power_track_width: 0.4\n")
        def with_track(net: str, length: float, width: float) -> dict[str, str]:
            return self.checks("U6", "C404329", "B.Cu", 0, (20, -25), track(net, 1, -2, 1 + length, -2, width))
        self.assertEqual(with_track("VIN_PROT", 34.9, 0.22), {"supply_track_narrow": "FAIL"})
        self.assertEqual(with_track("VIN_PROT", 34.9, 0.3), {}, "one step narrower is how routers pass a tight spot")
        self.assertEqual(with_track("VIN_PROT", 4.0, 0.22), {}, "a short neck")
        self.assertEqual(with_track("SIGNAL", 34.9, 0.15), {})

    def documents(self, text: str, **nets: str) -> list[str]:
        pads = {n.removeprefix("p"): (float(n[1:]), 0.0, net) for n, net in nets.items()}
        pcb = self.dir / "main.kicad_pcb"
        pcb.write_text(f"(kicad_pcb {part('J1', 'F.Cu', 0, 0, pads)})", encoding="utf-8")
        (self.dir / "CALIBRATION.md").write_text(text, encoding="utf-8")
        return [f.detail for fs in fitting_audit.document_pins(self.dir, {"main": pcb}).values() for f in fs]

    def test_document_that_names_the_old_pins(self) -> None:
        nets = {"p1": "RS485_B", "p2": "RS485_A", "p3": "GND", "p4": "VIN_RAW"}
        found = self.documents("## 3. RS-485 (USB adapter on J1 pins 3 A+ / 4 B−)", **nets)
        self.assertEqual(len(found), 1)
        self.assertIn("CALIBRATION.md:1", found[0])
        self.assertIn("pin 4 B−", found[0])
        for fine in ("USB adapter on J1 pins 2 A+ / 1 B−, GND on pin 3", "J1 pin 3 GND, J1 pin 4 VIN", "J1 pin 1 faces north", "J7 pin 3 A+"):
            with self.subTest(fine):
                self.assertEqual(self.documents(fine, **nets), [])

    def test_other_boards_with_the_same_connector_name_do_not_hide_it(self) -> None:
        main, crown = self.dir / "main.kicad_pcb", self.dir / "crown.kicad_pcb"
        main.write_text(f"(kicad_pcb {part('J1', 'F.Cu', 0, 0, {'2': (0, 0, 'RS485_A'), '3': (1, 0, 'GND')})})")
        crown.write_text(f"(kicad_pcb {part('J1', 'F.Cu', 0, 0, {'2': (0, 0, '+5V'), '3': (1, 0, 'I2C_SDA')})})")
        doc = self.dir / "a.md"
        for text, boards in (("J1 pins 3 A+", ["main"]), ("J1 pin 3 SDA", []), ("J1 pin 2 A+", [])):
            with self.subTest(text):
                doc.write_text(text)
                self.assertEqual(list(fitting_audit.document_pins(self.dir, {"crown": crown, "main": main})), boards)

    def test_dated_reviews_may_keep_old_pins(self) -> None:
        self.documents("", p1="GND", p2="SDA")
        (self.dir / "product").mkdir()
        (self.dir / "product" / "review.md").write_text("J1 pin 1 SDA")
        self.assertEqual(fitting_audit.document_pins(self.dir, {"main": self.dir / "main.kicad_pcb"}), {})

    def test_axes_are_read_from_the_spec(self) -> None:
        spec = self.dir / "hardware/product/spec.yaml"
        spec.parent.mkdir(parents=True)
        spec.write_text('a: 1\nsensor_axes:   # board axes\n  crown.U6: { x: "-x", y: "+y", z: "+z" }\nother:\n  main.U5: { x: "+x" }\n')
        self.assertEqual(fitting_audit.spec_axes(self.dir, "v1"), {"crown.U6": {"x": "-x", "y": "+y", "z": "+z"}})


if __name__ == "__main__":
    unittest.main()
