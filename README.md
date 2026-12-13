# hardware-product-os

Self-contained **Claude-format plugin** (`.claude-plugin/plugin.json`) compatible with both **Claude Code** and **Devin CLI / Devin Desktop**. It turns physical-product repositories into a governed, multi-agent manufacturing and commercialization pipeline without coupling any target repo to a sibling checkout path.

## Install

### Claude Code (Per-Project via GitHub Marketplace)
In any target hardware repo's `.claude/settings.json`:
```json
{
  "extraKnownMarketplaces": {
    "hardware-product-os": {
      "source": {
        "source": "github",
        "repo": "vbartusevicius/hardware-product-os"
      }
    }
  },
  "enabledPlugins": {
    "hardware-product-os@hardware-product-os": true
  }
}
```
Then once per clone, run inside that repo:
```bash
claude plugin install hardware-product-os@hardware-product-os --scope project
```

### Devin CLI / Devin Desktop
```bash
devin plugins install vbartusevicius/hardware-product-os
```
*(Or for local development before pushing: `devin plugins install --local ./hardware-product-os`.)*

## Target Repo Contract

Target hardware repositories remain completely standalone — they only need two pure data files:
- `product/state.yaml` — current stage, physical proof count, gate criteria, open blockers, next action
- `product/economics.yaml` — landed COGS & gross margin across volume tiers (`qty_5`, `qty_50`, `qty_500`)

Validate any product repo against the contract:
```bash
python3 scripts/validate_product_repo.py /path/to/product-repo
```

Audit any KiCad PCB + JLCPCB BOM/CPL release pack for `B.Cu` `180°` flip bugs, Pin-1 rotation mismatches, undersized custom footprints, and shifted connector centroids:
```bash
python3 scripts/jlc_cpl_audit.py path/to/board.kicad_pcb path/to/bom_jlc.csv path/to/cpl_jlc.csv
```

Audit any repository's `README.md` for above-the-fold clarity, cognitive load, broken local links/images/anchors, dark/light `<picture>` support, unverified hardware claims, and unused repo visual assets:
```bash
python3 scripts/readme_audit.py /path/to/repo
```

Consolidate BOMs, deduplicate JLCPCB uploads, catch footprint-as-LCSC bugs, and prepare multi-vendor upload packs across multiple hardware repos:
```bash
python3 scripts/portfolio_procure.py --qty 5 --vat 0.21 --out /tmp/procure-pack /path/to/repo1 /path/to/repo2
```

## Components

### Custom Subagents (`agents/`)
| Agent | Role | Write Access |
| --- | --- | --- |
| `chief-product-officer` | Stage-gate orchestrator (`max-nesting: 2`), portfolio ROI, GO/FIX/KILL calls | State & memos |
| `ee-designer` | SKiDL, OR-Tools CP-SAT placement, FastRoute, SPICE, isolation/EMC | `hardware/**` |
| `mech-designer` | CadQuery enclosures, tolerance stackups, DFM/DFA, JLC3DP/JLCCNC/molding | `mechanical/**` |
| `fw-dsp-engineer` | C++17/ESP-IDF, FPGA/Verilator/cocotb, WASM DSP, WebUI, MQTT/HA | Firmware/DSP |
| `adversarial-hw-auditor` | Independent pre-fab datasheet, SPICE, DRC, 3D solid & physics auditor | **Read-only** |
| `first-principles-architect` | Radical cross-domain challenger (PCB, enclosure, sealing/IP, physics, clean-sheet redesigns) | **Read-only** |
| `sealing-waterproofing-engineer` | Forensic IP65/IP67/IP68 waterproofing, O-ring, potting & CTE-shear auditor | **Read-only** |
| `supply-chain-buyer` | Live stock/price, dual-sourcing, JLC extended-fee cuts, RFQs, carts | BOM/procurement |
| `compliance-legal` | EU CE/RED/LVD/EMC/RoHS/WEEE/GPSR, OSS licenses, trademarks/patents | Compliance docs |
| `bench-test-engineer` | Bring-up scripts, EOL/ICT test jigs, real measurement capture -> `bench/results/` | Bench/tests |
| `finance-gtm-analyst` | Landed COGS @ 5/25/100/500, gross margin, break-even, EU pricing & GTM | Commercial docs |
| `container-engineer` | Dockerfiles, `compose.yaml` profiles, multi-arch pinning, host-leakage elimination | Docker/CI |
| `ui-ux-brand-designer` | Hardware UI/UX, cognitive-load audit, intuitive layout, brand & enclosure CMF systems | **Read-only** |
| `readme-architect` | Product README mini-landing-page architecture, cognitive-load audit & DX storytelling | **Read-only** |

### Orchestrator Skills (`skills/`)
- `/hardware-product-os:docker-env` — Audit, standardize, or execute workflows inside Docker via `scripts/drun.py`.
- `/hardware-product-os:product-pulse` — Audit current stage, blockers, and economics; refresh `product/state.yaml`.
- `/hardware-product-os:challenge-design` — Run `scripts/design_xray.py` + `first-principles-architect` for high-value, zero-noise PCB/enclosure/sealing/physics challenges & ground-up clean-sheet redesign blueprints.
- `/hardware-product-os:audit-3d-mechanics` — Run `scripts/cad_audit.py` inside Docker `cad` to verify single-solid integrity, interference, and physical attachment load paths.
- `/hardware-product-os:audit-waterproofing` — Spawn `sealing-waterproofing-engineer` for forensic IP65/IP67/IP68 waterproofing, O-ring stackup, potting & cable-entry scrutiny.
- `/hardware-product-os:gate-review` — Run 4 parallel adversarial reviewers -> dated `GO / CONDITIONAL-FIX / NO-GO` memo.
- `/hardware-product-os:design-change` — Cross-domain ECO orchestrator (EE -> Mech -> FW -> Verification -> Margin delta).
- `/hardware-product-os:bom-cost-down` — Autonomous DFM & COGS optimization loop targeting Extended fees, single sources, and hand-fit labor.
- `/hardware-product-os:procure-pilot` — Generate verified JLCPCB/JLC3DP/JLCCNC/Mouser/DigiKey/TME order packs + Playwright DFM check (stops before payment).
- `/hardware-product-os:procure-portfolio` — Multi-product procurement optimizer consolidating BOMs/Gerbers/STLs across repos, comparing China + EU suppliers (JLCPCB, LCSC, PCBWay, AISLER, Eurocircuits, JLC3DP, JLCCNC, Craftcloud, TME) with post-July-2026 EU VAT/customs math.
- `/hardware-product-os:bench-bringup` — Scripted EVT/DVT bring-up & EOL test plan, logging measured evidence into `bench/results/`.
- `/hardware-product-os:compliance-dossier` — EU Technical File gap analysis, RoHS/WEEE/GPSR/RED/LVD/EMC roadmap, test-house RFQ.
- `/hardware-product-os:launch-gtm` — Pricing tiers, channel plan (Tindie/CrowdSupply/direct/B2B), launch assets, RMA/support policy.
- `/hardware-product-os:design-ui-ux` — Forensic UI/UX & cognitive-load audit, online instrument benchmarking, interactive side-by-side visual-direction studio, brand/color-palette + enclosure CMF design system rollout, visual QA & SSOT documentation.
- `/hardware-product-os:craft-readme` — Run `scripts/readme_audit.py` + `readme-architect` to craft a zero-cognitive-load product mini-landing-page `README.md` with dark/light `<picture>` visuals, frictionless quickstart, progressive disclosure, live Dark/Light GitHub preview QA, and link/claim verification.

### Plugin Lifecycle Hooks (`hooks/hooks.json` + `hooks.json`)
Bundled directly inside the plugin via `${CLAUDE_PLUGIN_ROOT}/hooks/*.py` (no per-repo hook config required):
- `session_brief.py` (`SessionStart`): Injects a concise stage, blocker, and margin brief when `product/state.yaml` is present (silent no-op in non-hardware repos).
- `guard_generated_edits.py` (`PreToolUse` on edits): Blocks accidental hand-edits to generated artifacts (`WebAssets.h*`, `BuildVersion.h`, `compile_commands.json`, `hardware/releases/**`, `.kicad_pcb`) and flags `.kicad_dru` changes.
- `enforce_docker_first.py` (`PreToolUse` on shell): Mechanically blocks bare host invocations of `pio`, `pytest`, `ruff`, `clang-tidy`, `kicad-cli`, `ngspice`, `verilator`, `yosys`, `npm`, `pip`, `brew`, etc. when a repo has Docker config — suggesting the repo's exact compose service (`HOST_OK=1` escape hatch for physical USB flashing).
- `compact_tool_log.py` (`PostToolUse`): Offloads oversized tool output (> 8 KB) to a temp log directory to prevent UI freezes and context bloat without dirtying `git status`.
- `stop_gate_check.py` (`Stop`): Checks uncommitted generated junk or modified `.kicad_dru` files before finishing.
