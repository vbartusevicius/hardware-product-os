"""Routing must be impossible without a placement that was made and checked first."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_project  # noqa: E402
import placement_record  # noqa: E402
import route_board  # noqa: E402

HOOK = ROOT / "hooks" / "require_placement.py"
COMPOSE = 'services:\n  eda:\n    image: sample\n    entrypoint: ["/bin/bash", "-c"]\n'


def pcb_text(parts: dict[str, tuple[float, float]], net: str = "GND") -> str:
    body = "".join(
        f'(footprint "R" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}") (pad "1" smd rect (at 0 0) (size 1 1) (net "{net}")))'
        for ref, (x, y) in parts.items())
    return f"(kicad_pcb {body})"


class Sample(unittest.TestCase):
    placer = "resolve_overlaps.py"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "sample"
        scripts = self.repo / "hardware" / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "layout.py").touch()
        (scripts / self.placer).touch()
        (self.repo / "product").mkdir()
        (self.repo / "product" / "state.yaml").write_text("active_variant: v1\n", encoding="utf-8")
        (self.repo / "compose.yaml").write_text(COMPOSE, encoding="utf-8")
        self.pcb = placement_record.layout_path(self.repo, "v1", "main")
        self.pcb.parent.mkdir(parents=True)


class TestRecord(Sample):
    def test_record_follows_positions_and_circuit(self) -> None:
        self.pcb.write_text(pcb_text({"R1": (1, 1), "R2": (5, 5)}), encoding="utf-8")
        self.assertEqual(placement_record.problem(self.pcb, self.pcb), "no placement record")
        placement_record.write(self.pcb, "kept")
        self.assertIsNone(placement_record.problem(self.pcb, self.pcb))
        for changed in (pcb_text({"R1": (1, 2), "R2": (5, 5)}), pcb_text({"R1": (1, 1), "R2": (5, 5)}, "VCC")):
            self.pcb.write_text(changed, encoding="utf-8")
            self.assertIn("moved or the circuit changed", placement_record.problem(self.pcb, self.pcb))


class TestHook(Sample):
    def run_hook(self, command: str, cwd: Path | None = None) -> int:
        proc = subprocess.run(
            [sys.executable, str(HOOK)], capture_output=True, text=True, check=False,
            input=json.dumps({"tool_input": {"command": command}, "cwd": str(cwd or self.repo)}),
            env={k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"})
        self.assertIn(proc.returncode, (0, 2), proc.stderr)
        if proc.returncode:
            self.assertEqual(json.loads(proc.stdout)["reason"], proc.stderr.strip())
            self.assertIn("route_board.py", proc.stderr)
        return proc.returncode

    def test_routing_needs_a_valid_record(self) -> None:
        route = 'docker compose run --rm -T eda "python3 hardware/scripts/layout.py main route 300"'
        dsn = 'docker compose run --rm -T eda "fastroute -de hardware/build/v1/main/main.dsn -do x.ses"'
        for command in (route, dsn):
            self.assertEqual(self.run_hook(command), 2, "a board that does not exist yet")
        self.pcb.write_text(pcb_text({"R1": (1, 1)}), encoding="utf-8")
        self.assertEqual(self.run_hook(route), 2, "a board without a record")
        self.assertEqual(self.run_hook(f"cd {self.repo} && {route}", self.repo.parent), 2, "from the parent folder")
        placement_record.write(self.pcb, "kept")
        for command in (route, dsn):
            self.assertEqual(self.run_hook(command), 0)
        self.assertEqual(self.run_hook(f"HARDWARE_VARIANT=v2 {route}"), 2, "another variant has its own record")
        self.pcb.write_text(pcb_text({"R1": (9, 1)}), encoding="utf-8")
        self.assertEqual(self.run_hook(route), 2, "a part moved")

    def test_fresh_build_is_blocked_and_other_commands_are_not(self) -> None:
        self.assertEqual(self.run_hook("python3 hardware/scripts/build.py v1 --fresh"), 2)
        for command in (
            "python3 hardware/scripts/build.py v1 --test",
            "python3 hardware/scripts/layout.py main sync",
            "python3 hardware/scripts/layout.py main autoplace",
            "grep -n 'layout.py main route' README.md",
            "git commit -m 'explain layout.py main route'",
            f"python3 {ROOT}/scripts/route_board.py . main",
        ):
            self.assertEqual(self.run_hook(command), 0, command)

    def test_projects_with_their_own_build_script_are_left_alone(self) -> None:
        route = "python3 hardware/scripts/layout.py main route"
        (self.repo / "hardware" / "scripts" / self.placer).unlink()
        self.assertEqual(self.run_hook(route), 2, "a stored placement needs a record without a placer too")
        (self.repo / "hardware" / "scripts" / "layout.py").unlink()
        self.assertEqual(self.run_hook(route), 0)


class TestRouteBoard(Sample):
    """The eda container is replaced by a stand-in that does what each project command does."""

    def setUp(self) -> None:
        super().setUp()
        self.commands: list[str] = []
        self.netlist = ["R1", "R2", "#PWR1"]
        self.placed = {"R1": (1.0, 1.0), "R2": (5.0, 5.0)}
        self.drc: dict = {"violations": [], "unconnected_items": []}
        self.fail_on = self.stderr = ""
        patch = mock.patch.object(route_board, "eda", self.eda)
        patch.start()
        self.addCleanup(patch.stop)

    def eda(self, project: Path, variant: str, command: str) -> None:
        name = command.split(">")[0].split("layout.py ")[-1].strip()
        self.commands.append("drc" if "pcb drc" in name else "netlist" if "gen_circuits" in name else name)
        if self.fail_on and self.fail_on in name:
            raise route_board.StepFailed(name)
        if "gen_circuits" in name:
            net = project / "hardware/build/v1/main/main.net"
            net.parent.mkdir(parents=True, exist_ok=True)
            net.write_text("(export (components " + "".join(f'(comp (ref "{r}") (value "1k"))' for r in self.netlist) + ") (nets (net (name \"GND\") " + "".join(f'(node (ref "{r}") (pin "1"))' for r in self.netlist) + ")))", encoding="utf-8")
        elif name.endswith("sync"):
            self.pcb.write_text(pcb_text(self.placed), encoding="utf-8")
        elif "pcb drc" in name:
            (project / name.split("--output ")[1].split()[0]).write_text(json.dumps(self.drc), encoding="utf-8")

    def run_board(self, *options: str) -> int:
        self.commands.clear()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = route_board.main([str(self.repo), "main", *options])
        self.stderr = err.getvalue()
        return code

    def test_new_board_runs_the_placer_before_the_router(self) -> None:
        self.assertEqual(self.run_board(), 0, self.stderr)
        self.assertEqual(self.commands, ["netlist", "main autoplace --write --all", "main sync", "drc", "main route", "main tidy-silk", "drc"])
        self.assertIsNone(placement_record.problem(self.pcb, self.pcb))

    def use_many_placements(self, routed: dict[str, tuple[int, int]]) -> None:
        """The plan lists its reserved areas; `routed` gives (unrouted, vias) for each placement."""
        plan = placement_record.plan_path(self.repo, "v1", "main")
        plan.parent.mkdir(parents=True)
        plan.write_text("frame:\n  size: { x: 9, y: 9 }\nplacement:\n  # none\n  keepouts: []\nparts: {}\n", encoding="utf-8")
        current = [""]

        def place_board(project: Path, *args: object) -> None:
            if args[0] == "apply":
                current[0] = Path(args[1]).name
                self.commands.append(f"apply {current[0]}")
                self.placed = {"R1": (1.0, 1.0), "R2": (5.0, 1.0 + list(routed).index(current[0]))}
                self.pcb.write_text(pcb_text(self.placed), encoding="utf-8")
                return
            self.commands.append("place-board")
            self.seeds = args[args.index("--seeds") + 1]
            Path(args[1]).mkdir(parents=True, exist_ok=True)
            (Path(args[1]) / "candidates.json").write_text(json.dumps({"candidates": list(routed)}), encoding="utf-8")

        stand_in = self.eda

        def eda(project: Path, variant: str, command: str) -> None:
            if " route " in command + " " and current[0]:
                unrouted, vias = routed[current[0]]
                self.pcb.write_text(pcb_text(self.placed)[:-1] + "(via (at 1 1))" * vias + ")", encoding="utf-8")
                self.drc = {"violations": [], "unconnected_items": [{"type": "unconnected_items"}] * unrouted}
            stand_in(project, variant, command)
            if "trial_drc" in command:
                self.drc = {"violations": [], "unconnected_items": []}

        for name, fake in (("place_board", place_board), ("eda", eda)):
            patch = mock.patch.object(route_board, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def test_number_of_placements(self) -> None:
        self.use_many_placements({"s1.kicad_pcb": (0, 9)})
        for options, seeds in (((), 12), (("--placements", "36"), 36)):
            self.assertEqual(self.run_board("--replace", *options), 0, self.stderr)
            self.assertEqual(self.seeds, seeds)

    def test_best_routed_placement_is_kept(self) -> None:
        self.use_many_placements({"s4.kicad_pcb": (1, 2), "s1.kicad_pcb": (0, 9), "s7.kicad_pcb": (0, 5)})
        self.assertEqual(self.run_board(), 0, self.stderr)
        self.assertIn("(at 5.0 3.0)", self.pcb.read_text(encoding="utf-8"))
        self.assertEqual(route_board.copper(self.pcb), (5, 0))
        self.assertEqual(self.commands.count("main route 1"), 3)
        self.assertNotIn("main route", self.commands)  # the best one is finished, so it is not routed again
        self.assertIsNone(placement_record.problem(self.pcb, self.pcb))

    def test_placement_that_misses_a_planned_distance_is_not_routed(self) -> None:
        rule = "placement:\n  close:\n    - { part: R1, to: R2, max: 4.0, net: GND }\n"
        self.use_many_placements({"s4.kicad_pcb": (0, 2), "s1.kicad_pcb": (0, 9), "s7.kicad_pcb": (0, 1)})
        plan = placement_record.plan_path(self.repo, "v1", "main")
        plan.write_text(plan.read_text(encoding="utf-8") + rule.replace("4.0", "3.1"), encoding="utf-8")
        self.assertEqual(self.run_board(), 0, self.stderr)
        self.assertEqual(self.commands.count("main route 1"), 2)
        self.assertIn("(at 5.0 1.0)", self.pcb.read_text(encoding="utf-8"))

        plan.write_text(rule.replace("4.0", "2.0"), encoding="utf-8")
        record = placement_record.record_path(self.pcb)
        record.unlink()
        for option in ((), ("--record",)):
            self.assertEqual(self.run_board(*option), 1)
            self.assertIn("planned_distance_missed", self.stderr)
            self.assertNotIn("main route", self.commands)
            self.assertFalse(record.is_file())

    def test_project_step_after_placing_runs_before_routing(self) -> None:
        scripts = self.repo / "hardware/scripts"
        (scripts / self.placer).unlink()
        (scripts / "placer.py").touch()
        self.use_many_placements({"s4.kicad_pcb": (0, 2)})
        self.assertEqual(self.run_board(), 0, self.stderr)
        steps = ["finish" if "uncross_and_align" in c else c for c in self.commands]
        self.assertLess(steps.index("apply s4.kicad_pcb"), steps.index("finish"))
        self.assertLess(steps.index("finish"), steps.index("main route 60"))

    def test_unfinished_best_placement_is_routed_again(self) -> None:
        self.use_many_placements({"s4.kicad_pcb": (3, 2), "s1.kicad_pcb": (1, 9)})
        self.run_board()
        self.assertIn("(at 5.0 2.0)", self.pcb.read_text(encoding="utf-8"))
        self.assertIn("main route", self.commands)

    def test_replace_starts_from_the_stored_board_and_restores_it_on_failure(self) -> None:
        before = pcb_text({"R1": (7, 7), "R2": (8, 8)})
        self.pcb.write_text(before, encoding="utf-8")
        routed = {"s4.kicad_pcb": (0, 2)}
        self.use_many_placements(routed)
        self.placed = {"R1": (7.0, 7.0), "R2": (8.0, 8.0)}
        self.assertEqual(self.run_board("--replace"), 0, self.stderr)
        self.assertNotIn("main autoplace --write --all", self.commands)
        self.pcb.write_text(before, encoding="utf-8")
        self.fail_on = "main route"
        self.drc = {"violations": [], "unconnected_items": [{"type": "unconnected_items"}] * 3}
        routed["s4.kicad_pcb"] = (3, 0)
        self.assertEqual(self.run_board("--replace"), 1)
        self.assertIn("none of the placements", self.stderr)
        self.assertEqual(self.pcb.read_text(encoding="utf-8"), before)

    def test_reserved_areas_must_be_listed(self) -> None:
        plan = self.repo / "plan.yaml"
        for text, listed in (("keepouts:\n  - { x0: 1 }\n", True), ("placement:\n  seed: 1\n  keepouts: []\n", True),
                             ("frame:\n  keepouts: []\n", False), ("# keepouts:\nparts: {}\n", False)):
            plan.write_text(text, encoding="utf-8")
            self.assertEqual(placement_record.lists_reserved_areas(plan), listed, text)

    def test_kept_board_places_only_new_parts(self) -> None:
        self.pcb.write_text(pcb_text({"R1": (1, 1)}), encoding="utf-8")
        self.assertEqual(self.run_board("--place-only"), 0)
        self.assertEqual(self.commands, ["netlist", "main autoplace --write R2", "main sync", "drc"])

    def test_bad_placement_is_never_routed(self) -> None:
        cases = {
            "overlap": {"violations": [{"type": "courtyards_overlap", "items": []}], "unconnected_items": []},
            "not on the board": None, "stacked": None,
        }
        for text, drc in cases.items():
            self.drc = drc or {"violations": [], "unconnected_items": []}
            self.placed = {"overlap": {"R1": (1, 1), "R2": (5, 5)}, "stacked": {"R1": (0, 0), "R2": (0, 0)}}.get(text, {"R1": (1, 1)})
            self.assertEqual(self.run_board("--replace"), 1)
            self.assertIn(text, self.stderr)
            self.assertNotIn("main route", self.commands)
            self.assertFalse(placement_record.record_path(self.pcb).exists())

    def test_failed_placer_puts_the_old_layout_back(self) -> None:
        old = pcb_text({"R1": (7, 7), "R2": (8, 8)})
        self.pcb.write_text(old, encoding="utf-8")
        self.fail_on = "autoplace"
        self.assertEqual(self.run_board("--replace"), 1)
        self.assertEqual(self.pcb.read_text(encoding="utf-8"), old)

    def test_unrouted_board_fails(self) -> None:
        self.drc = {"violations": [], "unconnected_items": [{"type": "unconnected_items", "items": []}]}
        self.assertEqual(self.run_board(), 1)
        self.assertIn("1 unrouted", self.stderr)

    def test_record_changes_nothing_on_the_board(self) -> None:
        self.assertEqual(self.run_board("--record"), 2)
        old = pcb_text({"R1": (7, 7), "R2": (8, 8)})
        self.pcb.write_text(old, encoding="utf-8")
        self.assertEqual(self.run_board("--record"), 0)
        self.assertEqual(self.commands, ["netlist", "drc"])
        self.assertEqual(self.pcb.read_text(encoding="utf-8"), old)

    def test_without_a_placer_only_a_stored_placement_is_recorded_and_routed(self) -> None:
        (self.repo / "hardware/scripts" / self.placer).unlink()
        self.assertEqual(self.run_board(), 2)
        self.pcb.write_text(pcb_text(self.placed), encoding="utf-8")
        self.assertEqual(self.run_board("--record"), 0, self.stderr)
        self.assertEqual(self.run_board("--replace"), 2)
        self.assertEqual(self.commands, [])
        self.assertEqual(self.run_board(), 0, self.stderr)
        self.assertEqual(self.commands, ["netlist", "main sync", "drc", "main route", "main tidy-silk", "drc"])
        self.netlist.append("R3")
        self.assertEqual(self.run_board(), 1)
        self.assertIn("R3", self.stderr)


class TestCheck(Sample):
    def test_release_must_match_the_recorded_placement(self) -> None:
        def verdict(pcb: Path) -> str:
            return check_project._check_placement(self.repo, pcb, "main", "v1")["verdict"]

        self.pcb.write_text(pcb_text({"R1": (1, 1)}), encoding="utf-8")
        released = self.repo / "main.kicad_pcb"
        released.write_text(self.pcb.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(verdict(released), "NOT CHECKED")
        placement_record.write(self.pcb, "kept")
        self.assertEqual(verdict(released), "PASS")
        released.write_text(pcb_text({"R1": (2, 1)}), encoding="utf-8")
        self.assertEqual(verdict(released), "NOT CHECKED")


if __name__ == "__main__":
    unittest.main()
