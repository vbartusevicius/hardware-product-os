"""The board audit must catch each fault that a project's own test once caught, and stay quiet on a good board."""

from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import board_3d  # noqa: E402
import board_audit  # noqa: E402
import panel_audit  # noqa: E402

# ref: (footprint, x, y, rotation, {pad: (x, y, net)})
Parts = dict[str, tuple[str, float, float, float, dict[str, tuple[float, float, str]]]]


def good() -> Parts:
    return {
        "U1": ("Package_SO:SO-4", 0, 0, 0, {"1": (0, -1, "+3V3"), "2": (0, 1, "GND"), "3": (-4, -1, "SIG"), "4": (-4, 1, "+5V")}),
        "C1": ("Capacitor_SMD:C_0402", 2, 0, 0, {"1": (0, -0.5, "+3V3"), "2": (0, 0.5, "GND")}),
        "R1": ("Resistor_SMD:R_0402", -8, 0, 0, {"1": (0, -0.5, "SIG"), "2": (0, 0.5, "GND")}),
        "D1": ("Diode_SMD:D_SMA", -8, 5, 0, {"1": (-2, 0, "+5V"), "2": (2, 0, "GND")}),
        "J1": ("Conn:X_1x02", 9, 9, 0, {"1": (0, 0, "+3V3"), "2": (1, 0, "GND")}),
    }


class TestAntennaBan(unittest.TestCase):
    def test_radio_module_without_its_copper_ban(self) -> None:
        """CellBridge's base had ground on three layers under the ESP32's antenna and passed DRC (2026-12-30)."""
        board = ('(kicad_pcb\n{0}(layers\n{0}{0}(0 "F.Cu" signal)\n{0}{0}(4 "In1.Cu" signal)\n{0}{0}(2 "B.Cu" signal)\n{0})\n'
                 '{0}(footprint "{1}"\n{0}{0}(zone (layers {2}) (keepout (copperpour {3}))))\n'
                 '{0}(zone (layers "*.Cu") (keepout (copperpour not_allowed)))\n)')
        everywhere, module = '"F.Cu" "In1.Cu" "B.Cu"', "RF_Module:ESP32-S3-WROOM-1"
        for name, layers, pour, severities in (
            (module, everywhere, "allowed", ["FAIL"]), (module, everywhere, "not_allowed", []), (module, '"*.Cu"', "not_allowed", []),
            (module, '"F.Cu"', "not_allowed", ["FAIL"]), (module, '"F&B.Cu"', "not_allowed", ["FAIL"]),
            (module, '"F&B.Cu" "In1.Cu"', "not_allowed", []),
            ("own:ESP32-C3-MINI-1", everywhere, "allowed", ["FAIL"]), ("LED:WS2812B-MINI", everywhere, "allowed", []),
            ("RF_Module:ESP32-S3-WROOM-1U", everywhere, "allowed", []), ("RF_Module:ESP32-WROOM-32UE", everywhere, "allowed", []),
            ("RF_Module:HOPERF_RFM9XW_SMD", everywhere, "allowed", ["WARN"]), ("RF_Module:ESP-12E", everywhere, "allowed", ["WARN"]),
        ):
            for indent in ("\t", "  "):
                found = board_audit.antenna_ban(board.format(indent, name, layers, pour))
                self.assertEqual([f.severity for f in found], severities, (name, layers, pour))


class TestBoardAudit(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def pcb(self, parts: Parts, name: str = "main") -> Path:
        path = self.dir / name / f"{name}.kicad_pcb"
        path.parent.mkdir(exist_ok=True)
        blocks = "".join(
            f'(footprint "{lib}" (layer "F.Cu") (at {x} {y} {rot}) (property "Reference" "{ref}")'
            + "".join(f'(pad "{n}" smd rect (at {px} {py}) (size 0.4 0.4) (net "{net}"))' for n, (px, py, net) in pads.items()) + ")"
            for ref, (lib, x, y, rot, pads) in parts.items())
        path.write_text(f"(kicad_pcb {blocks})", encoding="utf-8")
        return path

    def net(self, parts: Parts) -> Path:
        nets: dict[str, list[tuple[str, str]]] = {}
        for ref, (*_, pads) in parts.items():
            for n, (_x, _y, net) in pads.items():
                nets.setdefault(net, []).append((ref, n))
        comps = "".join(f'(comp (ref "{r}") (value "x") (footprint "{p[0]}"))' for r, p in parts.items())
        wires = "".join(f'(net (name "{n}") {"".join(f"""(node (ref "{r}") (pin "{p}"))""" for r, p in m)})' for n, m in nets.items() if n)
        path = self.dir / "main.net"
        path.write_text(f"(export (components {comps}) (nets {wires}))", encoding="utf-8")
        return path

    def cpl(self, name: str, rows: list[tuple]) -> Path:
        path = self.dir / name / f"{name}_cpl_jlc.csv"
        path.write_text("Designator,Mid X,Mid Y,Layer,Rotation\n" + "".join(f"{r},{x}mm,{y}mm,{side},{rot}\n" for r, x, y, side, rot in rows))
        return path

    def checks(self, board: Parts, design: Parts | None = None, *, drc: dict | None = None, bom: str = "C1,D1,J1,R1,U1", hand: str = "") -> dict[str, str]:
        pcb = self.pcb(board)
        report = {"source": "main.kicad_pcb", "included_severities": ["error"], "ignored_checks": [], "violations": [], "unconnected_items": []}
        pcb.with_name("drc.json").write_text(json.dumps(report | (drc or {})))
        path = pcb.with_name("main_bom_jlc.csv")
        path.write_text(f'Comment,Designator,Footprint,LCSC Part #\nx,"{bom}",f,C1\n')
        pcb.with_name("main_hand_fit.csv").write_text(f"Designator\n{hand}\n")
        found = board_audit.audit(pcb, path, "main", self.net(design or good()), self.dir / "none.kicad_pcb")
        return {f.check: f.severity for f in found}

    def changed(self, ref: str, pads: dict) -> Parts:
        parts = good()
        lib, x, y, rot, old = parts[ref]
        parts[ref] = (lib, x, y, rot, {**old, **pads})
        return parts

    def test_good_board_is_clean(self) -> None:
        self.assertEqual(self.checks(good()), {})

    def test_board_differs_from_netlist(self) -> None:
        self.assertEqual(self.checks(self.changed("U1", {"3": (-4, -1, "+5V")}))["net_differs"], "FAIL")
        missing = good()
        del missing["R1"]
        self.assertEqual(self.checks(missing)["parts_missing"], "FAIL")
        self.assertEqual(self.checks(good(), missing)["parts_not_in_netlist"], "FAIL")
        design = self.changed("U1", {"5": (-4, 3, "GND")})
        self.assertEqual(self.checks(good(), design)["pin_without_pad"], "FAIL")

    def test_renamed_net_is_no_fault_but_a_split_net_is(self) -> None:
        renamed = {r: (*p[:4], {n: (x, y, "SIG_B" if net == "SIG" else net) for n, (x, y, net) in p[4].items()}) for r, p in good().items()}
        self.assertEqual(self.checks(renamed), {"net_renamed": "WARN"})
        self.assertEqual(self.checks(self.changed("R1", {"1": (0, -0.5, "SIG_B")}))["net_differs"], "FAIL")

    def test_shorted_and_open_parts(self) -> None:
        shorted = self.changed("R1", {"1": (0, -0.5, "GND")})
        self.assertEqual(self.checks(shorted, shorted)["shorted_part"], "FAIL")
        alone = self.changed("R1", {"1": (0, -0.5, "NOWHERE")})
        self.assertEqual(self.checks(alone, alone)["open_part"], "FAIL")

    def test_supply_shorted_through_a_reversed_diode(self) -> None:
        reversed_ = self.changed("D1", {"1": (-2, 0, "GND"), "2": (2, 0, "+5V")})
        self.assertEqual(self.checks(reversed_, reversed_), {"supply_shorted_by_diode": "FAIL"})

    def test_upside_down_part_is_a_hint(self) -> None:
        turned = good()
        turned["C1"] = (turned["C1"][0], 1, 0, 0, {"1": (0, 0.5, "+3V3"), "2": (0, -0.5, "GND")})
        self.assertEqual(self.checks(turned), {"upside_down": "WARN"})

    def test_part_in_no_list(self) -> None:
        self.assertEqual(self.checks(good(), bom="C1,D1,R1,U1"), {"part_in_no_list": "FAIL"})
        self.assertEqual(self.checks(good(), bom="C1,D1,R1,U1", hand="J1"), {})

    def test_drc_report(self) -> None:
        error = {"type": "clearance", "severity": "error"}
        self.assertEqual(self.checks(good(), drc={"violations": [error]}), {"drc": "FAIL"})
        self.assertEqual(self.checks(good(), drc={"violations": [error | {"severity": "exclusion"}]}), {"drc_excluded": "WARN"})
        self.assertEqual(self.checks(good(), drc={"unconnected_items": [{}]}), {"unrouted": "FAIL"})
        self.assertEqual(self.checks(good(), drc={"ignored_checks": [{"key": "clearance"}]}), {"drc_switched_off": "FAIL"})
        self.assertEqual(self.checks(good(), drc={"source": "other.kicad_pcb"}), {"drc": "NOT CHECKED"})
        self.assertEqual([f.severity for f in board_audit.drc(self.pcb(good(), "bare"), None)], ["NOT CHECKED"])

    def test_release_older_than_the_layout(self) -> None:
        released, layout = self.pcb(good()), self.pcb(good(), "layout")
        self.assertEqual(board_audit.stored_layout(released, layout), [])
        layout.write_text(layout.read_text() + " ")
        self.assertEqual([f.check for f in board_audit.stored_layout(released, layout)], ["release_out_of_date"])

    def test_links_between_boards(self) -> None:
        spec = self.dir / "hardware" / "product" / "spec.yaml"
        spec.parent.mkdir(parents=True)
        spec.write_text("boards:\n  interconnects:\n    - from: main\n      refs: { main: J1, ui: J1 }\n")
        links = board_audit.spec_links(self.dir, "")
        self.assertEqual(links, [{"main": "J1", "ui": "J1"}])
        main, ui = self.pcb(good()), self.pcb(good(), "ui")
        self.assertEqual(board_audit.board_links({"main": main, "ui": ui}, links), {})
        swapped = self.pcb(self.changed("J1", {"1": (0, 0, "GND"), "2": (1, 0, "+3V3")}), "ui")
        found = board_audit.board_links({"main": main, "ui": swapped}, links)
        self.assertEqual([f.severity for f in found["main"]], ["FAIL"])
        self.assertEqual([f.severity for f in board_audit.board_links({"main": main}, links)["main"]], ["NOT CHECKED"])

    def test_panel_is_the_sum_of_its_boards(self) -> None:
        def shifted(offset: int, dx: float, prefix: str) -> Parts:
            return {f"{r[0]}{int(r[1:]) + offset}": (lib, x + dx, y, rot, {n: (px, py, prefix + net) for n, (px, py, net) in pads.items()})
                    for r, (lib, x, y, rot, pads) in good().items()}
        rows = [("C1", 2, 0, "Top", 0), ("R1", -8, 0, "Top", 90)]
        more = [("C101", 52, 0, "Top", 0), ("R101", 42, 0, "Top", 90)]
        boards = {}
        for name in ("main", "ui"):
            boards[name] = (self.pcb(good(), name), self.cpl(name, rows))

        def run(parts: Parts, placed: list[tuple]) -> list[str]:
            return [f.check for f in board_audit.panel_matches_boards(self.pcb(parts, "panel"), self.cpl("panel", placed), boards)]

        one, two = good(), shifted(100, 50, "UI_")
        # Both boards look alike here, so each is compared with the first copy; the second copy must then be reported.
        boards.pop("ui")
        self.assertEqual(run(one, rows), [])
        self.assertEqual(run(one | two, rows + more), ["panel_parts"])
        self.assertEqual(run(one, [rows[0]]), ["panel_cpl"])
        self.assertEqual(run(one, [rows[0], ("R1", -8, 0, "Top", 180)]), ["panel_cpl"])
        self.assertEqual(run(one, [rows[0], ("R1", -7, 0, "Top", 90)]), ["panel_cpl"])
        self.assertEqual(run(self.changed("R1", {"1": (0, -0.5, "GND")}), rows), ["panel_nets"])
        self.assertEqual(run(two, more), [])

    def test_break_off_holes_keep_clear_of_copper_and_parts(self) -> None:
        def run(extra: str, assembled: set[str] | None = None) -> list[str]:
            holes = "".join(f'(pad "" np_thru_hole circle (at {i * 0.9:.1f} 0) (size 0.6 0.6) (drill 0.6))' for i in range(6))
            path = self.dir / "panel.kicad_pcb"
            path.write_text(f'(kicad_pcb (footprint "MB" (layer "F.Cu") (at 0 0) (property "Reference" "MB1") {holes}) {extra})')
            return panel_audit.hole_clearance(path, panel_audit.parse_board(path)[0], assembled)

        def track(y: float) -> str:
            return f'(segment (start -5 {y}) (end 9 {y}) (width 0.2) (layer "F.Cu"))'

        def part(y: float) -> str:
            return (f'(footprint "R" (layer "F.Cu") (at 2 {y} 90) (property "Reference" "R1") (fp_rect (start -1 -0.5) (end 1 0.5) (layer "F.CrtYd"))'
                    f'(pad "1" smd rect (at -0.5 0 90) (size 0.4 0.4)) (pad "" np_thru_hole circle (at 0 0) (size 0.6 0.6) (drill 0.6)))')

        self.assertEqual(run(track(0.71)), [])
        self.assertIn("track", run(track(0.69))[0])
        self.assertEqual(run(part(2.31)), [])  # turned by 90 degrees, so its courtyard reaches 1 mm up and down
        self.assertIn("R1", run(part(2.2))[0])
        self.assertEqual(run(part(2.2), assembled={"C9"}), [])  # fitted by hand after breaking
        area = "(zone (filled_polygon (layer F.Cu) (pts (xy -9 -9) (xy 9 -9) (xy 9 {0}) (xy -9 {0}))))"
        self.assertEqual(run(area.format(-0.61)), [])
        self.assertIn("copper area", run(area.format(5))[0])

    def test_3d_boxes_follow_the_scene(self) -> None:
        # A 2 x 1 x 4 mm body, turned by 90 degrees about the vertical axis and moved 10 mm to the right.
        scene = {"scenes": [{"nodes": [0]}], "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
                 "accessors": [{"min": [0, 0, 0], "max": [0.002, 0.001, 0.004]}],
                 "nodes": [{"children": [1]}, {"name": "U1", "translation": [0.01, 0, 0], "rotation": [0, 0.5**0.5, 0, 0.5**0.5], "children": [2]},
                           {"name": "=>[0:1]", "mesh": 0}]}
        text = json.dumps(scene).encode()
        low, high = board_3d.glb_boxes(b"glTF" + struct.pack("<II", 2, 0) + struct.pack("<I", len(text)) + b"JSON" + text)["U1"]
        for got, want in zip(low + high, (10, 0, -2, 14, 1, 0)):
            self.assertAlmostEqual(got, want, places=6)

    def test_heights_and_models(self) -> None:
        def part(ref: str, **more: object) -> dict:
            return {"ref": ref, "footprint": "X", "side": "back", "models": 1, "missing": [], "declared": None, **more}

        def run(*parts: dict, limit: float | None = 1.7) -> dict[str, str]:
            return {f.check: f.severity for f in board_audit.judge_3d({"parts": list(parts), "limits": {"front": 9, "back": limit}})}

        self.assertEqual(run(part("C1", model_height=1.6)), {})
        self.assertEqual(run(part("C1", model_height=1.8)), {"too_tall": "FAIL"})
        self.assertEqual(run(part("C1", model_height=1.6, declared=1.8)), {"too_tall": "FAIL"})
        self.assertEqual(run(part("C1", model_height=1.6, declared=1.0)), {"height_stated_too_low": "WARN"})
        self.assertEqual(run(part("C1")), {"height_unknown": "NOT CHECKED"})
        self.assertEqual(run(part("C1", model_height=8), limit=None), {"height_limit": "NOT CHECKED"})
        self.assertEqual(run(part("C1", models=0), limit=None), {"height_limit": "NOT CHECKED"})
        self.assertEqual(run(limit=None), {})  # no parts on that side
        self.assertEqual(run(part("C1", declared=1, missing=["a.step"])), {"model_missing": "NOT CHECKED"})
        self.assertEqual(run(part("C1", model_height=1, off_centre=1.9, outside=4.0)), {"model_position": "WARN"})
        self.assertEqual(run(part("C1", model_height=1, off_centre=0.4, outside=3.3)), {})  # a USB socket past the edge
        self.assertIsNone(board_3d.declared("C1", "X", {"heights": {"default": 1.2}}, {}))
        self.assertEqual(board_3d.declared("C1", "X", {"heights": {"C1": 1.0}}, {"X": {"body_max": 1.45}}), 1.45)


if __name__ == "__main__":
    unittest.main()
