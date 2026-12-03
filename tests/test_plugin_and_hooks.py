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
next_action: "Run /hardware-product-os:gate-review v1"
open_blockers:
  - "No independent /gate-review executed yet"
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
        for event in ("SessionStart", "PreToolUse", "PostToolUse", "Stop"):
            self.assertIn(event, devin_hooks)
            for entry in devin_hooks[event]:
                cmd = entry["hooks"][0]["command"]
                self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/", cmd)
        self.assertEqual(len(devin_hooks["PreToolUse"]), 2)

    def test_agents_frontmatter_and_auditor_readonly(self) -> None:
        agents = sorted((PLUGIN_ROOT / "agents").glob("*.md"))
        self.assertEqual(len(agents), 12)
        readonly_agents = {
            "adversarial-hw-auditor",
            "first-principles-architect",
            "sealing-waterproofing-engineer",
        }
        for agent_file in agents:
            fm = _parse_frontmatter(agent_file)
            self.assertEqual(fm.get("name"), agent_file.stem)
            self.assertTrue(fm.get("description"), f"Empty description in {agent_file}")
            tools = fm.get("allowed-tools")
            self.assertIsInstance(tools, list)
            if agent_file.stem in readonly_agents:
                for forbidden in ("edit", "write", "apply_patch"):
                    self.assertNotIn(forbidden, tools)

    def test_skills_frontmatter(self) -> None:
        skills = sorted((PLUGIN_ROOT / "skills").glob("*/SKILL.md"))
        self.assertEqual(len(skills), 12)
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

    def test_no_hardcoded_user_paths(self) -> None:
        forbidden_re = re.compile(r"/(Users|home)/[A-Za-z0-9._-]+/")
        skip_parts = {"__pycache__", ".git", ".pytest_cache"}
        for path in PLUGIN_ROOT.rglob("*"):
            if path.is_file() and not (skip_parts & set(path.parts)) and path.name != ".DS_Store":
                text = path.read_text(encoding="utf-8")
                self.assertIsNone(forbidden_re.search(text), f"Hardcoded user path in {path}")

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
                self.assertEqual(json.loads(proc.stdout)["decision"], "block")
            elif mode == "warn":
                self.assertIn("kicad_dru", json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"])
            else:
                self.assertEqual(proc.stdout.strip(), "")

    def test_compact_tool_log_hook(self) -> None:
        hook = PLUGIN_ROOT / "hooks" / "compact_tool_log.py"
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, CLAUDE_PROJECT_DIR=tmp)
            short = subprocess.run(
                [sys.executable, str(hook)],
                input=json.dumps({"tool_name": "exec", "tool_response": {"output": "ok"}}),
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(short.returncode, 0)
            self.assertEqual(short.stdout.strip(), "")

            long_out = "x" * 9000
            big = subprocess.run(
                [sys.executable, str(hook)],
                input=json.dumps({"tool_name": "exec", "tool_response": {"output": long_out}}),
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(big.returncode, 0)
            ctx = json.loads(big.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("archived to", ctx)
            m = re.search(r"archived to (\S+?)\. Keep", ctx)
            self.assertIsNotNone(m)
            archived = Path(m.group(1))
            self.assertTrue(archived.is_file())
            self.assertEqual(len(archived.read_text(encoding="utf-8")), 9000)
            archived.unlink()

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


if __name__ == "__main__":
    unittest.main()
