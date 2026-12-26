---
name: gate-review
description: Pre-spend multi-agent GO/NO-GO review. Spawns 4 independent specialist subagents in parallel (adversarial hardware auditor, supply-chain buyer, compliance counsel, finance analyst) and writes a dated investment memo.
argument-hint: "[stage or variant, e.g. evt | v1 | v3]"
triggers:
  - user
  - model
---

Run a rigorous, separation-of-powers **Stage-Gate Review** before spending money on PCB/PCBA, CNC/3D printing, tooling, or certification. Target: `$ARGUMENTS` (default: active variant & current stage in `product/state.yaml`).

Classify every criterion as either **pre-first-order** (electrical, assembly, supply, flashable firmware, and owner/operator safety) or **post-prototype bench** (measurements only the prototype can deliver). Do not block a first measurement prototype solely because post-prototype bench data is absent; do block it for any open pre-first-order FAIL. Never convert that permission into a claim of proven performance, and do not allow housing/tooling, extra board sets/spins, production spend, or scale-up before the required measured gates pass.

## Phase 1: Context Snapshot (Fast)

Read `product/state.yaml`, `product/economics.yaml`, `AGENTS.md`, and locate the repo's BOMs, releases, test suites, and any repo-local audit scripts (such as `.claude/skills/manufacturing-readiness-review/scripts/*.py` or `.claude/skills/hardware-review/SKILL.md`).

## Phase 2: Parallel Independent Subagent Audit

Spawn **four independent subagents in parallel** (keep prompts self-contained with exact file paths, variant, and Docker commands):

1. **`hardware-product-os:adversarial-hw-auditor`** (READ-ONLY):
   - Run `scripts/schematic_erc_audit.py <board.net>` + `scripts/jlc_cpl_audit.py <board.kicad_pcb> <bom_jlc.csv> <cpl_jlc.csv>` + `scripts/panel_audit.py <panel.kicad_pcb>` when a panel is being ordered + the repo's automated EDA/CAD/firmware verification suites + `scripts/cad_audit.py` (single-solid & attachment-graph check) + any repo-local mesh/fit audit scripts.
   - Audit `.kicad_dru` exclusions, xfails, datasheet abs-max/pinouts/heights (fetching PDFs/specs), silicon peripheral capabilities (e.g., native USB OTG vs fixed USB-Serial/JTAG, SPI IOMUX pins), isolation/safety, assembly paths, and sensor/acoustic physics.
   - Check that flashable firmware exists for every MCU on the board before a GO.
   - Return PASS/RISK/FAIL table + GO/NO-GO.
   - *(For outdoor, weatherproof, or submerged products, ALSO spawn **`hardware-product-os:sealing-waterproofing-engineer`** in parallel to audit every O-ring, wall permeability, potting slot, CTE shear, and cable penetration!)*
2. **`hardware-product-os:supply-chain-buyer`**:
   - Check live stock, Extended vs. Basic part counts, single-source risks, lifecycle/NRND, and landed cost at qty 5 / 25 / 100 / 500 across JLCPCB/LCSC + external distributors.
3. **`hardware-product-os:compliance-legal`**:
   - Audit EU CE/RED/LVD/EMC/RoHS/WEEE/GPSR applicability, mains/HV liability, OSS licenses (`LICENSE.md`), and trademark/patent blockers for the target sales model.
4. **`hardware-product-os:finance-gtm-analyst`**:
   - Re-evaluate `product/economics.yaml` against the latest BOM/enclosure estimates and EU competitors; report gross margin %, break-even units, and `VIABLE | MARGIN_RISK | REDESIGN_NEEDED`.

## Phase 3: Synthesize & Record

1. Collect all four reports. Do NOT smooth over disagreements or downgrade any `FAIL`.
2. Write `product/reviews/gate-<stage>-<YYYY-MM-DD>.md` containing:
   - Executive verdict: **`GO`** (zero FAIL items across all 4 lenses), **`CONDITIONAL-FIX`** (clear bounded fix list), or **`NO-GO / KILL`**
   - Consolidated FAIL items first, then RISK items, then PASS evidence
   - Updated COGS/margin table and minimal fix checklist to reach GO
   - Explicit split of pre-first-order gates vs post-prototype bench gates, including items only physical testing can prove
3. Update `product/state.yaml` with the review file path and resulting blockers.
