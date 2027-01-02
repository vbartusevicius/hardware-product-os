"""Self-contained validation tests for the hardware-product-os plugin and its hooks."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

SAMPLE_STATE = """\
product_name: Sample Sensor Node
repo: sample-sensor
active_variant: v1
portfolio_priority: 1
stage: P2_EVT_READY_TO_ORDER
physical_units_built: 0
units_sold: 0
next_action: "Run /hardware-product-os:check order"
open_blockers:
  - "No independent pre-order check executed yet"
  - "0 physical EVT boards ordered"
"""

SAMPLE_ECON = """\
currency: EUR
target_retail_ex_vat_eur: 79.00
tiers:
  qty_5:
    landed_cogs_eur: 86.00
    gross_margin_pct: -8.9
  qty_50:
    landed_cogs_eur: 47.00
    gross_margin_pct: 40.5
  qty_500:
    landed_cogs_eur: 24.00
    gross_margin_pct: 69.6
"""


def _parse_frontmatter(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
    assert m is not None, f"Missing YAML frontmatter in {path}"
    fm_text = m.group(1)
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(fm_text)
        assert isinstance(data, dict)
        return data
    except ImportError:
        result: dict[str, object] = {}
        list_key: str | None = None
        for line in fm_text.splitlines():
            if line.startswith("  - ") and list_key:
                result.setdefault(list_key, [])
                assert isinstance(result[list_key], list)
                result[list_key].append(line.strip()[2:].strip())
            elif ":" in line and not line.startswith(" "):
                k, v = line.split(":", 1)
                k, v = k.strip(), v.strip().strip("\"'")
                if v == "":
                    list_key = k
                    result[k] = []
                else:
                    list_key = None
                    result[k] = v
        return result


class TestPluginAndHooks(unittest.TestCase):
    def test_plugin_manifest_and_hook_parity(self) -> None:
        manifest_path = PLUGIN_ROOT / ".claude-plugin" / "plugin.json"
        self.assertTrue(manifest_path.is_file())
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "hardware-product-os")
        self.assertIn("version", data)

        marketplace_path = PLUGIN_ROOT / ".claude-plugin" / "marketplace.json"
        self.assertTrue(marketplace_path.is_file())
        mkt = json.loads(marketplace_path.read_text(encoding="utf-8"))
        self.assertEqual(mkt["name"], data["name"])
        self.assertTrue(mkt.get("description"))
        self.assertTrue(mkt.get("owner", {}).get("name"))
        self.assertEqual(len(mkt["plugins"]), 1)
        self.assertEqual(mkt["plugins"][0]["name"], data["name"])
        self.assertEqual(mkt["plugins"][0]["source"], "./")

        claude_hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        devin_hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("hooks", claude_hooks)
        self.assertEqual(claude_hooks["hooks"], devin_hooks)
        for event in ("SessionStart", "PreToolUse", "Stop"):
            self.assertIn(event, devin_hooks)
            for entry in devin_hooks[event]:
                cmd = entry["hooks"][0]["command"]
                self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/", cmd)
                self.assertTrue((PLUGIN_ROOT / "hooks" / re.search(r"hooks/(\w+\.py)", cmd).group(1)).is_file())
        self.assertEqual(len(devin_hooks["PreToolUse"]), 2)

    def test_agents_frontmatter_and_auditor_readonly(self) -> None:
        agents = sorted((PLUGIN_ROOT / "agents").glob("*.md"))
        self.assertEqual(len(agents), 13)
        readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
        readonly_agents = {
            "adversarial-hw-auditor",
            "first-principles-architect",
            "readme-architect",
            "sealing-waterproofing-engineer",
            "ui-ux-brand-designer",
        }
        for agent_file in agents:
            fm = _parse_frontmatter(agent_file)
            self.assertEqual(fm.get("name"), agent_file.stem)
            self.assertTrue(fm.get("description"), f"Empty description in {agent_file}")
            self.assertIn(fm.get("model", "inherit"), {"inherit", "opus", "sonnet", "haiku"})
            self.assertIn(fm.get("effort"), {"medium", "high"}, f"{agent_file.stem} would take the session's effort")
            row = f"{fm.get('model', 'session')} / {fm['effort']} |"
            readme_row = next(ln for ln in readme.splitlines() if ln.startswith(f"| `{agent_file.stem}`"))
            self.assertTrue(readme_row.endswith(row), f"README row of {agent_file.stem} should end with {row}")
            tools = fm.get("allowed-tools")
            self.assertIsInstance(tools, list)
            if agent_file.stem in readonly_agents:
                for forbidden in ("edit", "write", "apply_patch"):
                    self.assertNotIn(forbidden, tools)
                # Claude Code ignores allowed-tools in agents; this is the key it enforces.
                self.assertEqual(fm.get("disallowedTools"), "Edit, Write, NotebookEdit")

    def test_skills_frontmatter(self) -> None:
        skills = sorted((PLUGIN_ROOT / "skills").glob("*/SKILL.md"))
        self.assertEqual(len(skills), 14)
        for skill_file in skills:
            fm = _parse_frontmatter(skill_file)
            self.assertEqual(fm.get("name"), skill_file.parent.name)
            self.assertTrue(fm.get("description"), f"Empty description in {skill_file}")

    def test_rules_frontmatter(self) -> None:
        rules = sorted((PLUGIN_ROOT / "rules").glob("*.md"))
        self.assertEqual(len(rules), 4)
        for rule_file in rules:
            fm = _parse_frontmatter(rule_file)
            self.assertEqual(fm.get("trigger"), "glob")
            self.assertTrue(fm.get("globs"))

    def test_references_resolve(self) -> None:
        """Every skill, agent and script named in the instructions exists."""
        names = {p.parent.name for p in (PLUGIN_ROOT / "skills").glob("*/SKILL.md")}
        names |= {p.stem for p in (PLUGIN_ROOT / "agents").glob("*.md")}
        docs = [PLUGIN_ROOT / "AGENTS.md", PLUGIN_ROOT / "README.md"]
        for folder in ("agents", "skills", "rules"):
            docs += (PLUGIN_ROOT / folder).rglob("*.md")
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for name in re.findall(r"hardware-product-os:([a-z0-9-]+)", text):
                self.assertIn(name, names, f"{doc}: unknown {name}")
            for script in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/((?:scripts|rules|parts)/[\w.-]+\.(?:py|md))", text):
                self.assertTrue((PLUGIN_ROOT / script).is_file(), f"{doc}: missing {script}")

    def test_no_hardcoded_user_paths(self) -> None:
        forbidden_re = re.compile(rb"/(Users|home)/[A-Za-z0-9._-]+/")
        skip_parts = {"__pycache__", ".git", ".pytest_cache"}
        for path in PLUGIN_ROOT.rglob("*"):
            if path.is_file() and not (skip_parts & set(path.parts)) and path.name != ".DS_Store":
                self.assertIsNone(forbidden_re.search(path.read_bytes()), f"Hardcoded user path in {path}")

    def test_session_brief_hook_via_plugin_root_command(self) -> None:
        hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        cmd = hooks["SessionStart"][0]["hooks"][0]["command"]

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            (repo_dir / "product").mkdir()
            (repo_dir / "product" / "state.yaml").write_text(SAMPLE_STATE, encoding="utf-8")
            (repo_dir / "product" / "economics.yaml").write_text(SAMPLE_ECON, encoding="utf-8")

            env = dict(
                os.environ,
                CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT),
                CLAUDE_PROJECT_DIR=str(repo_dir),
            )
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(repo_dir),
                input=json.dumps({"source": "startup"}),
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            ctx = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
            for marker in ("[Hardware Product OS]", "Sample Sensor Node", "EUR 86.00", "40.5% GM)", "Top blockers:"):
                self.assertIn(marker, ctx)
            for marker in ("Evidence over simulation", "rules/eda-guardrails.md", "/hardware-product-os:check"):
                self.assertIn(marker, ctx)

            parent = subprocess.run(
                cmd, shell=True, cwd=tmp, input="{}", capture_output=True, text=True, check=False,
                env=dict(env, CLAUDE_PROJECT_DIR=str(repo_dir.parent)),
            )
            self.assertIn("P2_EVT_READY_TO_ORDER", parent.stdout)

        # Non-hardware repo without product/state.yaml exits cleanly with no output.
        with tempfile.TemporaryDirectory() as empty_tmp:
            env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT), CLAUDE_PROJECT_DIR=empty_tmp)
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=empty_tmp,
                input=json.dumps({"source": "startup"}),
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.strip(), "")

    def test_guard_generated_edits_hook(self) -> None:
        hook = PLUGIN_ROOT / "hooks" / "guard_generated_edits.py"
        cases = [
            ("lib/WebApi/WebAssets.h", 2, "block"),
            ("hardware/layout/v1/main/main.kicad_pcb", 2, "block"),
            ("hardware/releases/v1/main/main_gerbers.zip", 2, "block"),
            ("hardware/build/v1/main/main.net", 2, "block"),
            ("hardware/layout/v1/main/main.kicad_dru", 0, "warn"),
            ("hardware/circuits/common.py", 0, "allow"),
        ]
        for path, expected_rc, mode in cases:
            payload = {"tool_name": "edit", "tool_input": {"file_path": path}}
            proc = subprocess.run(
                [sys.executable, str(hook)],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, expected_rc, f"Failed for {path}: {proc.stdout}")
            if mode == "block":
                reason = json.loads(proc.stdout)["reason"]
                self.assertEqual(proc.stderr.strip(), reason)
            elif mode == "warn":
                self.assertIn("kicad_dru", json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"])
            else:
                self.assertEqual(proc.stdout.strip(), "")

    def test_stop_gate_check_hook(self) -> None:
        hook = PLUGIN_ROOT / "hooks" / "stop_gate_check.py"
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, CLAUDE_PROJECT_DIR=tmp)
            proc = subprocess.run(
                [sys.executable, str(hook)],
                input=json.dumps({"stop_hook_active": True}),
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.strip(), "")

    def test_enforce_docker_first_hook(self) -> None:
        hook = PLUGIN_ROOT / "hooks" / "enforce_docker_first.py"
        sample_compose = (
            "services:\n"
            "  eda:\n"
            "    profiles: ['hardware']\n"
            "    image: sample-eda\n"
            "  lint:\n"
            "    profiles: ['lint']\n"
            "    image: sample-lint\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "compose.yaml").write_text(sample_compose, encoding="utf-8")
            env = dict(os.environ, CLAUDE_PROJECT_DIR=tmp)

            blocked_cmds = [
                "pio test -e native",
                "pytest hardware/tests",
                "cd hardware && python3 -m pytest -q",
                "ruff check .",
                "kicad-cli pcb drc main.kicad_pcb",
                "python3 -m pip install requests",
                "brew install kicad",
                "npm run build",
            ]
            for cmd in blocked_cmds:
                proc = subprocess.run(
                    [sys.executable, str(hook)],
                    input=json.dumps({"tool_name": "exec", "tool_input": {"command": cmd}}),
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False,
                )
                self.assertEqual(proc.returncode, 2, f"Expected block for: {cmd}")
                out = json.loads(proc.stdout)
                self.assertEqual(out["decision"], "block")
                self.assertIn("eda (--profile hardware)", out["reason"])
                self.assertEqual(proc.stderr.strip(), out["reason"])

            allowed_cmds = [
                'docker compose --profile hardware run --rm -T eda "python3 -m pytest -q && ruff check ."',
                "git status && git diff --stat",
                "python3 hardware/scripts/build.py --eda --test",
                "HOST_OK=1 pio run -t upload",
            ]
            for cmd in allowed_cmds:
                proc = subprocess.run(
                    [sys.executable, str(hook)],
                    input=json.dumps({"tool_name": "exec", "tool_input": {"command": cmd}}),
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"Unexpected block for: {cmd} -> {proc.stdout}")
                self.assertEqual(proc.stdout.strip(), "")

            # A session opened in the parent folder still follows the project's Docker rule.
            proc = subprocess.run(
                [sys.executable, str(hook)],
                input=json.dumps({"tool_input": {"command": "pytest"}, "cwd": tmp}),
                capture_output=True, text=True, check=False,
                env=dict(os.environ, CLAUDE_PROJECT_DIR=str(Path(tmp).parent)),
            )
            self.assertEqual(proc.returncode, 2)

        # Repo without Dockerfiles or compose file is not blocked.
        with tempfile.TemporaryDirectory() as nodocker_tmp:
            env = dict(os.environ, CLAUDE_PROJECT_DIR=nodocker_tmp)
            proc = subprocess.run(
                [sys.executable, str(hook)],
                input=json.dumps({"tool_name": "exec", "tool_input": {"command": "pytest"}}),
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0)

    def test_drun_dispatcher(self) -> None:
        drun = PLUGIN_ROOT / "scripts" / "drun.py"

        with tempfile.TemporaryDirectory() as tmp1:
            (Path(tmp1) / "compose.yaml").write_text(
                "services:\n"
                "  eda:\n"
                "    profiles: [\"hardware\"]\n"
                "    image: test-eda\n"
                "    entrypoint: [\"bash\", \"-c\"]\n",
                encoding="utf-8",
            )
            res = subprocess.run(
                [sys.executable, str(drun), "--project-dir", tmp1, "--dry-run", "eda", "--", "pytest -q"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(
                res.stdout.strip(),
                "docker compose -f compose.yaml --profile hardware run --rm -T eda 'pytest -q'",
            )

        with tempfile.TemporaryDirectory() as tmp2:
            (Path(tmp2) / "docker-compose.yml").write_text(
                "services:\n"
                "  pcb:\n"
                "    image: test-pcb\n"
                "    entrypoint: [\"python3\"]\n",
                encoding="utf-8",
            )
            res = subprocess.run(
                [sys.executable, str(drun), "--project-dir", tmp2, "--dry-run", "pcb", "--", "python3", "-m", "pytest"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(
                res.stdout.strip(),
                "docker compose -f docker-compose.yml run --rm -T pcb -m pytest",
            )

    def test_design_xray_analyzer(self) -> None:
        xray = PLUGIN_ROOT / "scripts" / "design_xray.py"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "product").mkdir()
            (repo / "product" / "state.yaml").write_text(SAMPLE_STATE, encoding="utf-8")
            (repo / "product" / "economics.yaml").write_text(SAMPLE_ECON, encoding="utf-8")
            rel = repo / "hardware" / "releases" / "v1"
            (rel / "main").mkdir(parents=True)
            (rel / "ui").mkdir(parents=True)
            (rel / "main" / "main.kicad_pcb").write_text("(kicad_pcb)\n", encoding="utf-8")
            (rel / "ui" / "ui.kicad_pcb").write_text("(kicad_pcb)\n", encoding="utf-8")
            (rel / "main" / "main_cpl_jlc.csv").write_text(
                "Designator,Mid X,Mid Y,Layer,Rotation\nU1,1,1,Top,0\nR1,2,2,Bottom,0\n",
                encoding="utf-8",
            )
            chk_rows = ["Ref,LCSC,MPN,FP,Side,Rot,X,Stock,Library,Status"]
            for i in range(16):
                chk_rows.append(f"R{i},C{1000+i},MPN,0805,Top,0,0,500,expand,OK")
            (rel / "main" / "main_assembly_check.csv").write_text("\n".join(chk_rows) + "\n", encoding="utf-8")

            res = subprocess.run(
                [sys.executable, str(xray), "--json", str(repo)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["pcb"]["board_count"], 2)
            self.assertTrue(data["pcb"]["double_sided_smt"])
            self.assertEqual(data["pcb"]["jlc_extended_parts"], 16)
            joined_flags = "\n".join(data["structural_red_flags"])
            self.assertIn("DOUBLE_SIDED_PCBA", joined_flags)
            self.assertIn("EXTENDED_FEEDER_TAX", joined_flags)
            self.assertIn("MULTI_BOARD_SPRAWL", joined_flags)
            self.assertIn("MARGIN_PRESSURE", joined_flags)

    def test_cad_audit_cli_help(self) -> None:
        cad_audit = PLUGIN_ROOT / "scripts" / "cad_audit.py"
        res = subprocess.run(
            [sys.executable, str(cad_audit), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--contact-tol", res.stdout)
        self.assertIn("--check-svg", res.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            clean_svg = Path(tmp) / "clean.svg"
            clean_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg">'
                '<text x="10" y="20">Label A</text>'
                '<text x="10" y="60">Label B</text></svg>',
                encoding="utf-8",
            )
            r_ok = subprocess.run([sys.executable, str(cad_audit), "--check-svg", str(clean_svg)], capture_output=True, text=True, check=False)
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout)

            bad_svg = Path(tmp) / "bad.svg"
            bad_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg">'
                '<text x="10" y="20">Overlapping Label One</text>'
                '<text x="15" y="22">Overlapping Label Two</text></svg>',
                encoding="utf-8",
            )
            r_bad = subprocess.run([sys.executable, str(cad_audit), "--check-svg", str(bad_svg)], capture_output=True, text=True, check=False)
            self.assertEqual(r_bad.returncode, 1, r_bad.stdout)
            self.assertIn("OVERLAP", r_bad.stdout)

    def test_jlc_cpl_audit_catches_rotations_centroids_and_package_bugs(self) -> None:
        audit = PLUGIN_ROOT / "scripts" / "jlc_cpl_audit.py"
        # Minimal synthetic KiCad 10 board with:
        #  - U3 (SOIC-8 on B.Cu with KiCad Flip rot=180)
        #  - J2 (USB-C with edge-origin offset local Y=-1.5 at rot=90)
        #  - SW1 (4-pad TS-1187A vs 2-pad broken version)
        #  - R1, R2, R3 (B.Cu passives at KiCad rot=180 to test bottom_180_flip_bug)
        pcb_good = """\
(kicad_pcb (version 20241229)
  (footprint "Package_SO:SOIC-8" (layer "B.Cu") (at 80 90 180)
    (property "Reference" "U3")
    (pad "1" smd rect (at -1.91 -2.7) (size 0.65 1.3))
    (pad "4" smd rect (at 1.91 -2.7) (size 0.65 1.3))
    (pad "5" smd rect (at 1.91 2.7) (size 0.65 1.3))
    (pad "8" smd rect (at -1.91 2.7) (size 0.65 1.3))
  )
  (footprint "Connector_USB:TYPE-C" (layer "F.Cu") (at 125.75 109 90)
    (property "Reference" "J2")
    USB_C_PADS
  )
  (footprint "Button_Switch_SMD:SW_Push_1P1T_XKB_TS-1187A" (layer "F.Cu") (at 124.4 100.5 90)
    (property "Reference" "SW1")
    (pad "1" smd rect (at -3.0 -1.88) (size 1.0 0.75))
    (pad "1" smd rect (at 3.0 -1.88) (size 1.0 0.75))
    (pad "2" smd rect (at -3.0 1.88) (size 1.0 0.75))
    (pad "2" smd rect (at 3.0 1.88) (size 1.0 0.75))
  )
  (footprint "R_0603" (layer "B.Cu") (at 90 90 180) (property "Reference" "R1") (pad "1" smd rect (at -0.8 0) (size 0.6 0.8)) (pad "2" smd rect (at 0.8 0) (size 0.6 0.8)))
  (footprint "R_0603" (layer "B.Cu") (at 95 90 180) (property "Reference" "R2") (pad "1" smd rect (at -0.8 0) (size 0.6 0.8)) (pad "2" smd rect (at 0.8 0) (size 0.6 0.8)))
  (footprint "R_0603" (layer "B.Cu") (at 100 90 180) (property "Reference" "R3") (pad "1" smd rect (at -0.8 0) (size 0.6 0.8)) (pad "2" smd rect (at 0.8 0) (size 0.6 0.8)))
)
"""
        # Real USB-C pads, with the footprint origin 1.495 mm off their centre as in KiCad's own footprint
        usb = json.loads((PLUGIN_ROOT / "parts" / "C165948.json").read_text(encoding="utf-8"))["jlc"]["pads"]
        pcb_good = pcb_good.replace("USB_C_PADS", "\n    ".join(
            f'(pad "{n}" smd rect (at {x} {y - 1.495:.3f}) (size 0.3 1.45))' for n, x, y in usb))
        bom_csv = (
            "Comment,Designator,Footprint,LCSC Part #\n"
            "TJA1462AT,U3,SOIC-8,C3234095\n"
            "TYPE-C-31-M-12,J2,USB_C,C165948\n"
            "TS-1187A,SW1,SW_TS1187A,C318884\n"
            "10k,\"R1,R2,R3\",R_0603,C25804\n"
        )
        cpl_good = (
            "Designator,Mid X,Mid Y,Layer,Rotation\n"
            "U3,80.000mm,-90.000mm,Bottom,0\n"
            "J2,124.255mm,-109.000mm,Top,90\n"
            "SW1,124.400mm,-100.500mm,Top,90\n"
            "R1,90.000mm,-90.000mm,Bottom,0\n"
            "R2,95.000mm,-90.000mm,Bottom,0\n"
            "R3,100.000mm,-90.000mm,Bottom,0\n"
        )
        cpl_bad = (
            "Designator,Mid X,Mid Y,Layer,Rotation\n"
            "U3,80.000mm,-90.000mm,Bottom,180\n"
            "J2,125.750mm,-109.000mm,Top,90\n"
            "SW1,124.400mm,-100.500mm,Top,90\n"
            "R1,90.000mm,-90.000mm,Bottom,180\n"
            "R2,95.000mm,-90.000mm,Bottom,180\n"
            "R3,100.000mm,-90.000mm,Bottom,180\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "b.kicad_pcb").write_text(pcb_good, encoding="utf-8")
            (p / "bom.csv").write_text(bom_csv, encoding="utf-8")
            (p / "cpl_ok.csv").write_text(cpl_good, encoding="utf-8")
            (p / "cpl_bad.csv").write_text(cpl_bad, encoding="utf-8")

            r_ok = subprocess.run(
                [sys.executable, str(audit), "--json", str(p / "b.kicad_pcb"), str(p / "bom.csv"), str(p / "cpl_ok.csv")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_ok.returncode, 3, r_ok.stdout)
            ok = json.loads(r_ok.stdout)
            self.assertEqual((ok["verdict"], ok["fail_count"]), ("NOT CHECKED", 0))
            # A half-known part (orientation in the tables, but no size) is not a checked part
            self.assertEqual({u["lcsc"]: u["missing"] for u in ok["not_checked"]}, {
                "C3234095": ["footprint size"]})

            r_bad = subprocess.run(
                [sys.executable, str(audit), "--json", str(p / "b.kicad_pcb"), str(p / "bom.csv"), str(p / "cpl_bad.csv")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_bad.returncode, 1, r_bad.stdout)
            checks = {f["check"] for f in json.loads(r_bad.stdout)["findings"]}
            self.assertIn("pin1_orientation", checks)
            self.assertIn("centroid_offset", checks)
            self.assertIn("bottom_180_flip_bug", checks)

            bom_dup = bom_csv.replace('10k,"R1,R2,R3",R_0603,C25804', '10k,"R1,R2",R_0603,C25804\n10k_1%,R3,R_0603,C25804')
            (p / "bom_dup.csv").write_text(bom_dup, encoding="utf-8")
            r_dup = subprocess.run(
                [sys.executable, str(audit), "--json", str(p / "b.kicad_pcb"), str(p / "bom_dup.csv"), str(p / "cpl_ok.csv")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_dup.returncode, 1, r_dup.stdout)
            self.assertIn("duplicate_lcsc_bom_row", {f["check"] for f in json.loads(r_dup.stdout)["findings"]})

    def test_readme_audit_scores_good_and_catches_bad_readmes(self) -> None:
        audit = PLUGIN_ROOT / "scripts" / "readme_audit.py"
        with tempfile.TemporaryDirectory() as tmp:
            good_repo = Path(tmp) / "good"
            (good_repo / "docs" / "assets").mkdir(parents=True)
            (good_repo / "docs" / "assets" / "hero-dark.svg").write_text("<svg/>", encoding="utf-8")
            (good_repo / "docs" / "assets" / "hero-light.svg").write_text("<svg/>", encoding="utf-8")
            (good_repo / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
            (good_repo / "README.md").write_text(
                '<p align="center">\n'
                '  <picture>\n'
                '    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg">\n'
                '    <img alt="Acme Sensor hero banner" src="docs/assets/hero-light.svg" width="720">\n'
                '  </picture>\n'
                '</p>\n\n'
                '# Acme Sensor\n\n'
                '<p align="center">\n'
                '  <a href="#quickstart">Quickstart</a> · <a href="#how-it-works">How It Works</a> · <a href="docs/guide.md">Docs</a>\n'
                '</p>\n\n'
                'Monitor industrial pumps locally in 60 seconds with zero cloud lock-in.\n\n'
                '## Quickstart\n\n'
                '```bash\n'
                'docker compose up\n'
                '```\n\n'
                '## How It Works\n\n'
                '```mermaid\n'
                'graph LR; Sensor-->Gateway-->Dashboard;\n'
                '```\n\n'
                '<details>\n<summary>Build from source</summary>\n\nRun `make build`.\n\n</details>\n\n'
                '## License\n\nMIT\n',
                encoding="utf-8",
            )
            r_good = subprocess.run(
                [sys.executable, str(audit), "--json", "--strict", str(good_repo)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_good.returncode, 0, r_good.stdout + r_good.stderr)
            good_data = json.loads(r_good.stdout)
            self.assertEqual(good_data["verdict"], "PASS")
            self.assertGreaterEqual(good_data["score"], 90)
            self.assertEqual(good_data["grade"], "A")

            bad_repo = Path(tmp) / "bad"
            (bad_repo / "product").mkdir(parents=True)
            (bad_repo / "product" / "state.yaml").write_text(SAMPLE_STATE, encoding="utf-8")
            (bad_repo / "assets").mkdir()
            (bad_repo / "assets" / "unused_render.png").write_bytes(b"\x89PNG\r\n")
            dense_para = " ".join(["telemetry"] * 110)
            badges = "\n".join(
                f"![b{i}](https://img.shields.io/badge/check{i}-ok-blue)" for i in range(8)
            )
            (bad_repo / "README.md").write_text(
                "# Broken Product\n\n"
                f"{badges}\n\n"
                "This device is CE certified and production-ready today.\n\n"
                f"{dense_para}\n\n"
                "#### Skipped Heading\n\n"
                "See [missing file](docs/does-not-exist.md) and [missing section](#no-such-anchor).\n\n"
                "![](assets/missing.png)\n",
                encoding="utf-8",
            )
            r_bad = subprocess.run(
                [sys.executable, str(audit), "--json", str(bad_repo)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_bad.returncode, 1, r_bad.stdout)
            bad_data = json.loads(r_bad.stdout)
            checks = {f["check"] for f in bad_data["findings"]}
            for expected in (
                "BADGE_SOUP",
                "WALL_OF_TEXT",
                "HEADING_SKIP",
                "BROKEN_LOCAL_LINK",
                "BROKEN_ANCHOR",
                "BROKEN_LOCAL_IMAGE",
                "MISSING_ALT_TEXT",
                "UNVERIFIED_HW_CLAIM",
                "UNUSED_VISUAL_ASSETS",
            ):
                self.assertIn(expected, checks, f"Missing expected check {expected}; got {checks}")
            self.assertIn("assets/unused_render.png", bad_data["unused_visual_assets"])

    def test_portfolio_procure_consolidates_boms_and_models_eu_landed_cost(self) -> None:
        tool = PLUGIN_ROOT / "scripts" / "portfolio_procure.py"
        sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
        import portfolio_procure  # type: ignore

        # Verify EU post-July-2026 landed-cost math: EU vs CN_DDP vs CN_DAP
        eu = portfolio_procure.eu_landed_cost_eur(100.0, 10.0, category="3dp_plastic", region="EU", vat_rate=0.21)
        cn_small = portfolio_procure.eu_landed_cost_eur(100.0, 10.0, category="3dp_plastic", region="CN_DDP", vat_rate=0.21)
        cn_big_3dp = portfolio_procure.eu_landed_cost_eur(200.0, 20.0, category="3dp_plastic", region="CN_DAP", vat_rate=0.21)
        self.assertEqual(eu["duty_eur"], 0.0)
        self.assertEqual(eu["landed_total_eur"], 133.10)
        self.assertEqual(cn_small["duty_eur"], 3.0)
        self.assertEqual(cn_small["handling_eur"], 2.0)
        self.assertAlmostEqual(cn_big_3dp["duty_eur"], 14.30, places=2)
        self.assertEqual(cn_big_3dp["brokerage_eur"], 15.0)
        parcels = [
            portfolio_procure.eu_landed_cost_eur(goods, 0.0, category="components", customs_lines=12)
            for goods in (150.0, 151.0)
        ]
        self.assertEqual([(p["duty_eur"], p["handling_eur"]) for p in parcels], [(36.0, 24.0), (0.0, 24.0)])

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            for idx, (rname, extra_lcsc) in enumerate((("proj-a", "C99999"), ("proj-b", "C88888"))):
                repo = t / rname
                rel = repo / "hardware" / "releases" / "v1"
                (repo / "product").mkdir(parents=True)
                (repo / "product" / "state.yaml").write_text(
                    f"repo: {rname}\nactive_variant: v1\nstage: P2_EVT\n", encoding="utf-8"
                )
                (rel / "main").mkdir(parents=True)
                (rel / "enclosure").mkdir(parents=True)
                (rel / "enclosure" / "case.stl").write_text("solid x\nendsolid x\n", encoding="utf-8")
                (rel / "main" / "main_gerbers.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
                (rel / "main" / "main_cpl_jlc.csv").write_text("Designator,Mid X,Mid Y,Layer,Rotation\nR1,1,1,Top,0\n", encoding="utf-8")
                # Include duplicate LCSC row + C1206 footprint-misparse bug in proj-a
                bom_rows = [
                    "Comment,Designator,Footprint,LCSC Part #",
                    '10k,"R1,R2",R_0603,C25804',
                    "10k_dup,R3,R_0603,C25804",
                    f"IC1,U1,SOIC-8,{extra_lcsc}",
                ]
                if idx == 0:
                    bom_rows.append("100nF,C1,C_1206,C1206")
                (rel / "main" / "main_bom_jlc.csv").write_text("\n".join(bom_rows) + "\n", encoding="utf-8")
                (rel / "order_lcsc.csv").write_text(
                    "LCSC Part #,Quantity,MPN,Description\n"
                    "C25804,3,0603WAF1002T5E,10k 0603\n"
                    f"{extra_lcsc},1,MPN-{idx},IC\n",
                    encoding="utf-8",
                )
                (rel / "order_elsewhere.csv").write_text(
                    "Item,Quantity,Part,Mouser,Digi-Key,TME\n"
                    "MCU,1,Seeed XIAO ESP32C6,713-102010636,1597-102010636-ND,\n",
                    encoding="utf-8",
                )

            out_dir = t / "out"
            res = subprocess.run(
                [sys.executable, str(tool), "--qty", "5", "--out", str(out_dir), "--json", str(t / "proj-a"), str(t / "proj-b")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["consolidation"]["raw_lcsc_lines_sum"], 4)
            self.assertEqual(data["consolidation"]["unique_lcsc_lines"], 3)
            self.assertEqual(data["consolidation"]["shared_lcsc_parts"], 1)
            self.assertEqual(data["consolidation"]["external_shared_lines"], 1)
            warns = "\n".join(data["projects"][0]["boards"][0]["warnings"])
            self.assertIn("SUSPECT LCSC 'C1206'", warns)
            self.assertIn("merged 1 duplicate LCSC row", warns)
            self.assertTrue((out_dir / "lcsc_combined_qty5.csv").is_file())
            self.assertTrue((out_dir / "external_consolidated_qty5.csv").is_file())

    def test_hand_solder_order_covers_every_part_at_the_cheapest_quantity(self) -> None:
        sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
        import hand_solder_order as order  # type: ignore

        resistor = order.Offer("R-10K", "10k", "Passives", 5000, 20, 20, ((20, 0.02), (100, 0.003)))
        chip = order.Offer("CHIP", "IC", "ICs", 2, 1, 1, ((1, 4.0),))
        self.assertEqual(order.cheapest_quantity(resistor, order.with_spares(resistor, 21)), 100)
        self.assertEqual(order.with_spares(chip, 2), 2)
        self.assertIsNone(order.cheapest_quantity(chip, 3))

        offers = {"C10000": resistor, "C30000": chip, "C40000": chip}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repos = [root / "proj-a", root / "proj-b"]
            for repo in repos:
                release = repo / "hardware" / "releases" / "v1"
                release.mkdir(parents=True)
                (release / "order_lcsc.csv").write_text(
                    "LCSC Part Number,Quantity,Manufacturer Part Number,Value,Footprint,Designators\n"
                    "C10000,3,R,10k,R_0805,main:R1 main:R2 ui:R17\nC20000,1,OLD,IC,SOIC-8,main:U1\n"
                    "C10000,2,R,jumper,,off-board:Cable (main J1)\n",
                    encoding="utf-8",
                )
                (release / "order_elsewhere.csv").write_text(
                    "Item,Quantity,Part\nKit,1,SCREEN + JACK\nSensor,1,SENSOR X\n", encoding="utf-8"
                )
            choices_path = root / "choices.csv"
            header = "Part,Shop,Order number,Pieces per part,Unit EUR (est.),Reason\n"
            replacements = "C20000,LCSC,C30000,1,,sold out\nSCREEN,DigiKey,LCD-1,1,5,\nSCREEN,LCSC,C40000,1,,jack\n"
            choices_path.write_text(header + replacements, encoding="utf-8")

            def build(sets: int = 1) -> dict:
                return order.build_order(
                    repos, sets, order.read_choices(choices_path), 0.9, 20.0, root / "out", offers.get
                )

            self.assertEqual(build()["problems"], ["no shop chosen: 2x SENSOR X"])
            choices_path.write_text(header + replacements + "SENSOR,DigiKey,SENSOR-X,2,,\n", encoding="utf-8")
            summary = build()
            self.assertEqual(summary["problems"], [])
            self.assertEqual(summary["lcsc_customs_categories"], ["ICs", "Passives"])
            self.assertEqual(summary["lcsc"]["subtotal_eur"], 14.67)
            self.assertEqual(summary["other_shops_eur_est"], {"DigiKey": 10.0})
            self.assertEqual(summary["other_shops_without_price"], ["SENSOR-X"])
            upload = (root / "out" / "upload_lcsc.csv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(upload[1:], ["100,C10000,R-10K,10k", "2,C30000,CHIP,IC", "2,C40000,CHIP,IC"])
            digikey = (root / "out" / "upload_digikey.csv").read_text(encoding="utf-8")
            self.assertIn("SENSOR-X,4,proj-a;proj-b", digikey)

            choices_path.write_text(
                header.replace("Reason", "Reason,Minimum order")
                + replacements.replace("\n", ",\n")
                + "SENSOR,DigiKey,SENSOR-X,2,1,,10\n",
                encoding="utf-8",
            )
            for sets, ordered in ((1, 10), (2, 10), (3, 12)):
                offers["C30000"] = offers["C40000"] = order.Offer("CHIP", "IC", "ICs", 9, 1, 1, ((1, 4.0),))
                summary = build(sets)
                digikey = (root / "out" / "upload_digikey.csv").read_text(encoding="utf-8")
                self.assertIn(f"SENSOR-X,{ordered},proj-a;proj-b", digikey)
                self.assertEqual(summary["other_shops_eur_est"], {"DigiKey": 10.0 * sets + ordered})

            where_used = (root / "out" / "where_used.csv").read_text(encoding="utf-8")
            self.assertIn("proj-a,ui,R17,1,10k,R_0805,R,C10000,LCSC,C10000,,", where_used)
            self.assertIn("proj-b,,Kit,1,,,SCREEN + JACK,,DigiKey,LCD-1,,", where_used)
            self.assertIn("proj-b,off-board,Cable (main J1),2,jumper,,R,C10000", where_used)
            replacements_csv = (root / "out" / "replacements.csv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                replacements_csv[1:],
                [f"{name},main,U1,1,IC,SOIC-8,OLD,C20000,LCSC,C30000,yes,sold out" for name in ("proj-a", "proj-b")],
            )

            same_part = "C20000,Mouser,81-OLD,1,2,sold out at LCSC,"
            choices_path.write_text(
                header.replace("Reason", "Reason,Same part") + same_part + "yes\nSCREEN,DigiKey,LCD-1,1,5,,\n",
                encoding="utf-8",
            )
            build()
            self.assertIn(
                "proj-a,main,U1,1,IC,SOIC-8,OLD,C20000,Mouser,81-OLD,\"same part, other shop\",sold out at LCSC",
                (root / "out" / "replacements.csv").read_text(encoding="utf-8"),
            )
            choices_path.write_text(header.replace("Reason", "Reason,Same part") + same_part + "no\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Same part"):
                build()
            choices_path.write_text(header + replacements + "SENSOR,DigiKey,SENSOR-X,2,,\n", encoding="utf-8")

            offers["C30000"] = order.Offer("CHIP", "IC", "ICs", 1, 1, 1, ((1, 4.0),))
            del offers["C40000"]
            self.assertEqual(
                build()["problems"], ["C30000 CHIP (IC): need 2, stock 1", "C40000 (SCREEN + JACK): not sold at LCSC"]
            )
            choices_path.write_text(header + "C99999,LCSC,C30000,1,,stale\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "C99999"):
                build()

    def test_schematic_erc_audit_catches_all_8_blocker_classes(self) -> None:
        audit = PLUGIN_ROOT / "scripts" / "schematic_erc_audit.py"
        bad_net = """\
(export (version D)
  (components
    (comp (ref U1) (value STM32H735VGT6) (footprint Package_QFP:LQFP-100) (libsource (lib MCU) (part STM32H735VGT6)))
    (comp (ref U2) (value ESP32-C6-MINI-1-N8) (footprint RF_Module:ESP32-C6-MINI-1) (libsource (lib RF) (part ESP32-C6-MINI-1)))
    (comp (ref U14) (value AP2112K-3.3) (footprint Package_TO_SOT_SMD:SOT-23-5) (libsource (lib Reg) (part AP2112K)))
    (comp (ref D3) (value BAT54C) (footprint Package_TO_SOT_SMD:SOT-23) (libsource (lib Diode) (part BAT54C)))
    (comp (ref U7) (value TJA1027T) (footprint Package_SO:SOIC-8) (libsource (lib Interface) (part TJA1027T)))
    (comp (ref R44) (value 510) (footprint Resistor_SMD:R_0603_1608Metric) (libsource (lib Device) (part R)))
    (comp (ref Q8) (value 2N7002) (footprint Package_TO_SOT_SMD:SOT-23) (libsource (lib Transistor) (part 2N7002)))
    (comp (ref BZ1) (value MLT-5020) (footprint Buzzer:MLT-5020) (libsource (lib Device) (part Buzzer)))
    (comp (ref R6) (value 100k) (footprint Resistor_SMD:R_0603_1608Metric) (libsource (lib Device) (part R)))
    (comp (ref R7) (value 10k) (footprint Resistor_SMD:R_0603_1608Metric) (libsource (lib Device) (part R)))
    (comp (ref Q2) (value 2N7002) (footprint Package_TO_SOT_SMD:SOT-23) (libsource (lib Transistor) (part 2N7002)))
    (comp (ref Q11) (value 2N7002) (footprint Package_TO_SOT_SMD:SOT-23) (libsource (lib Transistor) (part 2N7002)))
    (comp (ref C1) (value 100nF) (footprint Capacitor_SMD:C_0603_1608Metric) (libsource (lib Device) (part C)))
  )
  (nets
    (net (code 1) (name GND)
      (node (ref U1) (pin 10)) (node (ref U1) (pin 74)) (node (ref U2) (pin 1))
      (node (ref Q8) (pin 2)) (node (ref Q2) (pin 2)) (node (ref BZ1) (pin 2))
      (node (ref Q11) (pin 2)) (node (ref C1) (pin 2))
    )
    (net (code 2) (name P3V3_MAIN)
      (node (ref U14) (pin 5)) (node (ref D3) (pin 1)) (node (ref U1) (pin 11))
      (node (ref U2) (pin 3)) (node (ref C1) (pin 1))
    )
    (net (code 3) (name P3V3_MCU)
      (node (ref D3) (pin 3)) (node (ref U1) (pin 19))
    )
    (net (code 4) (name P3V3_ESP)
      (node (ref U2) (pin 3))
    )
    (net (code 5) (name MCU_NRST)
      (node (ref U1) (pin 14)) (node (ref U2) (pin 20))
    )
    (net (code 6) (name VBAT_PROT)
      (node (ref R44) (pin 1)) (node (ref R6) (pin 1))
    )
    (net (code 7) (name KLINE_PULLUP_NODE)
      (node (ref R44) (pin 2)) (node (ref Q8) (pin 3))
    )
    (net (code 8) (name BUZZER_PWM)
      (node (ref U1) (pin 47)) (node (ref BZ1) (pin 1))
    )
    (net (code 9) (name KLINE_RX)
      (node (ref U7) (pin 1)) (node (ref U1) (pin 69))
    )
    (net (code 10) (name ADC_VBAT)
      (node (ref R6) (pin 2)) (node (ref R7) (pin 1)) (node (ref U1) (pin 23))
    )
    (net (code 11) (name VBAT_DIV_LO)
      (node (ref R7) (pin 2)) (node (ref Q2) (pin 3))
    )
    (net (code 12) (name DOIP_ACT_5V_EN)
      (node (ref U1) (pin 48)) (node (ref Q11) (pin 1))
    )
    (net (code 13) (name SWCLK)
      (node (ref U1) (pin 76))
    )
  )
)
"""
        good_net = """\
(export (version D)
  (components
    (comp (ref U1) (value STM32H723VGT6) (footprint Package_QFP:LQFP-100) (libsource (lib MCU) (part STM32H723VGT6)))
    (comp (ref U2) (value ESP32-S3-MINI-1-N8) (footprint RF_Module:ESP32-S3-MINI-1) (libsource (lib RF) (part ESP32-S3-MINI-1)))
    (comp (ref U14) (value SY8089AAAC) (footprint Package_TO_SOT_SMD:SOT-23-5) (libsource (lib Reg) (part SY8089)))
    (comp (ref U7) (value TJA1027T) (footprint Package_SO:SOIC-8) (libsource (lib Interface) (part TJA1027T)))
    (comp (ref R1) (value 4.7k) (footprint Resistor_SMD:R_0402_1005Metric) (libsource (lib Device) (part R)))
    (comp (ref R2) (value 100k) (footprint Resistor_SMD:R_0402_1005Metric) (libsource (lib Device) (part R)))
    (comp (ref Q11) (value 2N7002) (footprint Package_TO_SOT_SMD:SOT-23) (libsource (lib Transistor) (part 2N7002)))
    (comp (ref Q12) (value 2N7002) (footprint Package_TO_SOT_SMD:SOT-23) (libsource (lib Transistor) (part 2N7002)))
    (comp (ref BZ1) (value MLT-5020) (footprint Buzzer:MLT-5020) (libsource (lib Device) (part Buzzer)))
    (comp (ref D21) (value 1N4148W) (footprint Diode_SMD:D_SOD-123) (libsource (lib Device) (part D)))
    (comp (ref Q18) (value 2N7002) (footprint Package_TO_SOT_SMD:SOT-23) (libsource (lib Transistor) (part 2N7002)))
    (comp (ref J3) (value TC2030) (footprint Connector:TC2030) (libsource (lib Conn) (part Conn_01x06)))
    (comp (ref C1) (value 100nF) (footprint Capacitor_SMD:C_0402_1005Metric) (libsource (lib Device) (part C)))
    (comp (ref C2) (value 22uF) (footprint Capacitor_SMD:C_0603_1608Metric) (libsource (lib Device) (part C)))
  )
  (nets
    (net (code 1) (name GND)
      (node (ref U1) (pin 10)) (node (ref U2) (pin 1)) (node (ref R2) (pin 2))
      (node (ref Q11) (pin 2)) (node (ref Q12) (pin 2)) (node (ref Q18) (pin 2))
      (node (ref C1) (pin 2)) (node (ref C2) (pin 2))
    )
    (net (code 2) (name P3V3_MCU)
      (node (ref U1) (pin 19)) (node (ref R1) (pin 1)) (node (ref C1) (pin 1))
      (node (ref BZ1) (pin 1)) (node (ref D21) (pin 1))
    )
    (net (code 3) (name P3V3_ESP)
      (node (ref U2) (pin 3)) (node (ref C2) (pin 1))
    )
    (net (code 4) (name MCU_NRST)
      (node (ref U1) (pin 14)) (node (ref Q12) (pin 3))
    )
    (net (code 5) (name ESP_RST_DRV)
      (node (ref U2) (pin 20)) (node (ref Q12) (pin 1))
    )
    (net (code 6) (name KLINE_RX)
      (node (ref U7) (pin 1)) (node (ref U1) (pin 69)) (node (ref R1) (pin 2))
    )
    (net (code 7) (name BZ1_DRV)
      (node (ref BZ1) (pin 2)) (node (ref D21) (pin 2)) (node (ref Q18) (pin 3))
    )
    (net (code 8) (name DOIP_ACT_5V_EN)
      (node (ref U1) (pin 48)) (node (ref Q11) (pin 1)) (node (ref R2) (pin 1))
    )
    (net (code 9) (name SWDIO)
      (node (ref U1) (pin 72)) (node (ref J3) (pin 2))
    )
    (net (code 10) (name SWCLK)
      (node (ref U1) (pin 76)) (node (ref J3) (pin 4))
    )
  )
)
"""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "bad.net").write_text(bad_net, encoding="utf-8")
            (p / "good.net").write_text(good_net, encoding="utf-8")

            r_bad = subprocess.run(
                [sys.executable, str(audit), "--json", str(p / "bad.net")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_bad.returncode, 1, r_bad.stdout + r_bad.stderr)
            codes = {f["code"] for f in json.loads(r_bad.stdout)["findings"]}
            for expected in (
                "MCU_FAMILY_PINOUT_MISMATCH",
                "ESP32_STRAPPING_FLOATING",
                "RESET_DOMAIN_CLAMP",
                "LDO_THERMAL_OVERLOAD",
                "SMALL_SIGNAL_DIODE_IN_MCU_SUPPLY",
                "MISSING_IC_DECOUPLING",
                "HV_LOW_SIDE_SHUNT_SHORT",
                "RESISTOR_POWER_RATING_EXCEEDED",
                "DIRECT_INDUCTIVE_OR_LOWZ_LOAD",
                "INDUCTIVE_COIL_MISSING_FLYBACK",
                "OPEN_DRAIN_MISSING_PULLUP",
                "LOW_SIDE_HV_DIVIDER_BACKPOWER",
                "MISSING_SWD_DEBUG_ACCESS",
                "MOSFET_GATE_MISSING_PULL",
            ):
                self.assertIn(expected, codes, f"Missing expected ERC finding {expected}; got {codes}")

            r_good = subprocess.run(
                [sys.executable, str(audit), "--json", str(p / "good.net")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_good.returncode, 0, r_good.stdout + r_good.stderr)
            self.assertEqual(json.loads(r_good.stdout)["fail_count"], 0)

    def test_erc_accepts_rom_boot_access_and_local_rail_names(self) -> None:
        sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
        import schematic_erc_audit

        def netlist(nets: dict[str, list[tuple[str, int]]]) -> str:
            values = {"U1": "STM32G031F8P6", "Q1": "2N7002", "R1": "10k", "J1": "DOCK"}
            parts = "".join(f'(comp (ref {r}) (value "{v}"))' for r, v in values.items())
            body = "".join(f'(net (code {i}) (name {n}) ' + "".join(f"(node (ref {r}) (pin {p}))" for r, p in nodes) + ")"
                           for i, (n, nodes) in enumerate(nets.items(), 1))
            return f"(export (components {parts}) (nets {body}))"

        dock = {"ADAPT_NRST": [("U1", 6), ("J1", 16)], "I2C_SDA": [("U1", 1), ("J1", 14)], "I2C_SCL": [("U1", 20), ("J1", 15)]}
        boot = {"ADAPT_BOOT0": [("U1", 19), ("J1", 17)]}
        for rail in ("SGND", "ADAPT_3V3"):
            for extra, swd in ((boot, "WARN"), ({}, "FAIL")):
                gate = {"BST_EN": [("U1", 11), ("Q1", 1), ("R1", 1)], rail: [("R1", 2), ("Q1", 2)]}
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "a.net"
                    path.write_text(netlist({**dock, **extra, **gate}), encoding="utf-8")
                    found = {f.code: f.severity for f in schematic_erc_audit.audit_netlist(path)}
                self.assertEqual(found.get("MISSING_SWD_DEBUG_ACCESS"), swd)
                self.assertNotIn("MOSFET_GATE_MISSING_PULL", found)
        for net, rail in (("ADAPT_3V3", True), ("EN_3V3", False), ("PG_3V3", False)):
            self.assertEqual(schematic_erc_audit._is_logic_rail(net), rail, net)


if __name__ == "__main__":
    unittest.main()
