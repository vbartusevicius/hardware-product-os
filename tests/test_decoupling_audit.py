"""CellBridge's base passed DRC and SPICE with converter input capacitors 40 mm away (2026-12-30)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import decoupling_audit  # noqa: E402
from jlc_cpl_audit import FootprintInfo, PadInfo  # noqa: E402

BUCK = {"pins": {"1": "IN", "2": "GND", "3": "LX"}}
LOGIC = {"pins": {"1": "VCC", "2": "GND", "3": "A"}}


def footprint(ref: str, x: float, nets: list[str], lib_id: str = "L:F") -> FootprintInfo:
    pads = tuple(PadInfo(str(n), 0.0, 0.0, 1.0, 1.0, net) for n, net in enumerate(nets, 1))
    return FootprintInfo(ref, lib_id, "Top", x, 0.0, 0.0, pads)


def checks(record: dict, capacitor_x: float, coil_x: float = 3.0, capacitor_nets: tuple[str, str] = ("+5V", "GND")) -> dict[str, str]:
    fps = {fp.ref: fp for fp in (footprint("U1", 0, ["+5V", "GND", "SW"]), footprint("C1", capacitor_x, [*capacitor_nets]),
                                 footprint("L1", coil_x, ["SW", "+3V3"]))}
    return {f.check: f.severity for f in decoupling_audit.distances(fps, {"U1": record})}


class TestDecoupling(unittest.TestCase):
    def test_converter_input_capacitor(self) -> None:
        self.assertEqual(checks(BUCK, 3), {})
        self.assertEqual(checks(BUCK, 8), {"capacitor_far": "WARN"})
        self.assertEqual(checks(BUCK, 40), {"capacitor_far": "FAIL"})

    def test_other_chips_have_more_room(self) -> None:
        self.assertEqual(checks(LOGIC, 8), {})
        self.assertEqual(checks(LOGIC, 25), {"capacitor_far": "FAIL"})

    def test_coil_of_a_converter(self) -> None:
        self.assertEqual(checks(BUCK, 3, coil_x=36), {"coil_far": "FAIL"})

    def test_capacitor_between_two_supplies_does_not_count(self) -> None:
        fps = {"U1": footprint("U1", 0, ["+5V", "GND"]), "C1": footprint("C1", 1, ["+5V", "+3V3"]),
               "C2": footprint("C2", 30, ["+5V", "GND"])}
        found = decoupling_audit.distances(fps, {"U1": LOGIC})
        self.assertEqual([f.severity for f in found], ["FAIL"])
        self.assertIn("C2", found[0].detail)

    def test_pad_numbers_of_the_projects_own_footprint(self) -> None:
        turned = {"pins": {"1": "GND", "2": "VCC"}, "pad_to_pin": {"F": {"1": "2", "2": "1"}}}
        fps = {"U1": footprint("U1", 0, ["+5V", "GND"]), "C1": footprint("C1", 30, ["+5V", "GND"])}
        self.assertEqual(len(decoupling_audit.distances(fps, {"U1": turned})), 1)

    def test_distance_the_layout_plan_asks_for(self) -> None:
        """CellBridge's USB surge diode lay 70 mm from its socket although the plan said 6 mm (2026-12-30)."""
        plan = "placement:\n  close:\n    - { part: D1, to: J1, max: 6.0 }  # surge\n"
        for x, faults in ((6.5, 0), (70, 1)):
            fps = {"J1": footprint("J1", 0, ["VBUS", "GND"]), "D1": footprint("D1", x, ["VBUS", "GND"])}
            self.assertEqual(len(decoupling_audit.planned_distances(fps, plan)), faults, x)
        self.assertIn("D1 is not on the board", decoupling_audit.planned_distances({"J1": fps["J1"]}, plan)[0].detail)
        self.assertEqual(decoupling_audit.planned_distances(fps, "placement: {}\n"), [])
        ground = "- { part: D1, to: J1, max: 6.0, net: GND }"
        self.assertIn("GND", decoupling_audit.planned_distances(fps, ground)[0].detail)

    def test_every_way_to_write_a_distance_is_checked(self) -> None:
        fps = {"J1": footprint("J1", 0, ["VBUS", "GND"]), "D1": footprint("D1", 70, ["VBUS", "GND"])}
        for rule, severity in (("{ to: J1, part: D1, max: 6.0 }", "FAIL"), ('{ part: D1, to: J1, max: 6, net: "GND" }', "FAIL"),
                               ("{ part: D1, to: J1, max: 6.0, why: surge }", "FAIL"), ("{ part: D1, to: J1,\n        max: 6.0 }", "FAIL"),
                               ("{ part: D1, to: J1, max: 6.0, net: GDN }", "FAIL"), ("{ part: D1, to: J1, max: 90, net: GDN }", "FAIL"),
                               ("{ part: D1, to: J1, max: near }", "NOT CHECKED"), ("part: D1\n      to: J1\n      max: 6.0", "NOT CHECKED")):
            plan = f"placement:\n  close:\n    - {rule}\n"
            self.assertEqual([f.severity for f in decoupling_audit.planned_distances(fps, plan)], [severity], rule)
        self.assertEqual(decoupling_audit.planned_distances(fps, "close:\n  # - { part: D1, to: J1, max: 6.0 }\n"), [])

    def test_supply_pins_with_two_names_or_a_sign(self) -> None:
        for name, severities in (("VDD/VDDA", ["FAIL"]), ("VCC+", ["FAIL"]), ("IN+", []), ("PA15/PA14-BOOT0", [])):
            fps = {"U1": footprint("U1", 0, ["+3V3", "GND"]), "C1": footprint("C1", 60, ["+3V3", "GND"])}
            found = decoupling_audit.distances(fps, {"U1": {"pins": {"1": name, "2": "VSS/VSSA"}}})
            self.assertEqual([f.severity for f in found], severities, name)

    def test_every_shared_net_must_be_close(self) -> None:
        plan = "- { part: R1, to: U1, max: 2.0 }"
        far = FootprintInfo("R1", "L:F", "Top", 0.0, 0.0, 0.0, (PadInfo("1", 0.0, 0.0, 1.0, 1.0, "S+"), PadInfo("2", 9.0, 0.0, 1.0, 1.0, "S-")))
        fps = {"U1": footprint("U1", 0, ["S+", "S-"]), "R1": far}
        self.assertIn("S-", decoupling_audit.planned_distances(fps, plan)[0].detail)


if __name__ == "__main__":
    unittest.main()
