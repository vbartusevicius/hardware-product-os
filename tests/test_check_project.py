"""The project check must find every release itself and never call an unchecked board a PASS."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_project  # noqa: E402
import schematic_erc_audit  # noqa: E402

FAULTS = ROOT / "tests" / "fixtures" / "known_faults"
PINS_G6S = {"1": "P5V", "12": "COIL_N", "8": "NO"}


def _netlist(path: Path, comps: dict[str, tuple[str, str]], nets: dict[str, list[tuple[str, str]]]) -> Path:
    body = "".join(f'(comp (ref "{r}") (value "{v}") (fields (field (name "LCSC") "{c}")))' for r, (v, c) in comps.items())
    wires = "".join(f'(net (name "{n}") {"".join(f"""(node (ref "{r}") (pin "{p}"))""" for r, p in m)})' for n, m in nets.items())
    path.write_text(f"(export (components {body}) (nets {wires}))", encoding="utf-8")
    return path


class TestCheckProject(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "sample"
        (self.repo / "product").mkdir(parents=True)
        (self.repo / "product" / "state.yaml").write_text("active_variant: v2\n", encoding="utf-8")

    def _release(self, variant: str) -> None:
        board = next(p for p in sorted(FAULTS.rglob("*.kicad_pcb")) if any(p.parent.glob("*bom*.csv")))
        out = self.repo / "hardware" / "releases" / variant / "main"
        out.mkdir(parents=True)
        shutil.copy(board, out / "main.kicad_pcb")
        shutil.copy(next(board.parent.glob("*bom*.csv")), out / "main_bom_jlc.csv")
        shutil.copy(next(board.parent.glob("*cpl*.csv")), out / "main_cpl_jlc.csv")

    def test_no_release_is_not_a_pass(self) -> None:
        self.assertEqual(check_project.main([str(self.repo)]), 3)

    def test_known_fault_fails_and_old_variant_is_reported(self) -> None:
        self._release("v1")
        self._release("v2")
        result = check_project.check_project(self.repo)
        self.assertEqual(len(result["boards"]), 1)
        self.assertEqual(result["boards"][0]["parts"]["verdict"], "FAIL")
        self.assertEqual(result["boards"][0]["schematic"]["verdict"], "NOT CHECKED")
        self.assertEqual(result["skipped_variants"], ["hardware/releases/v1/main"])
        self.assertEqual(len(check_project.check_project(self.repo, all_variants=True)["boards"]), 2)
        self.assertEqual(check_project.main([str(self.tmp)]), 1)

    def test_routed_board_is_preferred_over_the_unrouted_one(self) -> None:
        self._release("v2")
        out = self.repo / "hardware" / "releases" / "v2" / "main"
        shutil.copy(out / "main.kicad_pcb", out / "main-routed.kicad_pcb")
        self.assertEqual(check_project._release_pcb(out / "main_bom_jlc.csv", "main").name, "main-routed.kicad_pcb")

    def test_board_without_release_blocks(self) -> None:
        layout = self.repo / "hardware" / "layout" / "v2" / "ui"
        layout.mkdir(parents=True)
        (layout / "ui.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
        self.assertEqual(check_project.check_project(self.repo)["boards_without_release"], ["ui"])

    def test_unreadable_release_is_not_checked(self) -> None:
        self._release("v2")
        (self.repo / "hardware/releases/v2/main/main_cpl_jlc.csv").unlink()
        self.assertEqual(check_project.check_project(self.repo)["boards"][0]["parts"]["verdict"], "NOT CHECKED")

    def test_missing_folder_is_a_usage_error(self) -> None:
        self.assertEqual(check_project.main([str(self.tmp / "absent")]), 2)


class TestRelayAndEmptyNetlist(unittest.TestCase):
    def _codes(self, comps, nets) -> set[str]:
        with tempfile.TemporaryDirectory() as tmp:
            return {f.code for f in schematic_erc_audit.audit_netlist(_netlist(Path(tmp) / "a.net", comps, nets))}

    def test_coil_pins_come_from_the_library(self) -> None:
        relay = {"K1": ("G6S-2F DC5", "C16707"), "D1": ("SS14", "")}
        nets = {n: [("K1", p)] for p, n in PINS_G6S.items()}
        self.assertIn("INDUCTIVE_COIL_MISSING_FLYBACK", self._codes(relay, nets))
        nets["P5V"].append(("D1", "1"))
        nets["COIL_N"].append(("D1", "2"))
        self.assertEqual(self._codes(relay, nets), set())

    def test_unknown_relay_is_not_checked(self) -> None:
        self.assertEqual(self._codes({"K1": ("ODD-RELAY", "")}, {"P5V": [("K1", "1")]}), {"RELAY_COIL_PINS_UNKNOWN"})

    def test_empty_netlist_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            self._codes({}, {})


if __name__ == "__main__":
    unittest.main()
