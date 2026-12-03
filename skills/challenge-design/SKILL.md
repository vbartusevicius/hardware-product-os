---
name: challenge-design
description: First-principles architectural red-team across PCB, enclosure, waterproofing/sealing, physics, and DFA. Runs quantitative design_xray.py, then spawns the read-only first-principles-architect to propose high-value upgrades and bold ground-up clean-sheet redesigns (zero cosmetic noise).
argument-hint: "[scope: all | pcb | enclosure | sealing | physics | clean-sheet] [--commercial]"
triggers:
  - user
---

Challenge the current hardware architecture from first principles for `$ARGUMENTS` (default: `all`).

**Strict Purpose:** Find **true, step-change engineering & commercial breakthroughs** — including brave, ground-up clean-sheet redesigns — with **zero cosmetic nitpicks or low-value noise**. Do NOT modify hardware source files during this skill; produce an evidence-backed decision memo so the owner can choose what to execute via `/hardware-product-os:design-change`.

## Phase 1: Quantitative Architecture X-Ray (Mandatory)

1. Run the plugin's quantitative complexity & cost-trap analyzer on the active repo:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/design_xray.py" .
   ```
2. Read `product/state.yaml`, `product/economics.yaml`, `hardware/product/spec.yaml` (if present), and any open review/checklist files (`product/reviews/`, `REVIEW_CHECKLIST.md`, `docs/feasibility.md`, `docs/lessons-learned.md`).

## Phase 2: Spawn Read-Only First-Principles Challenger

Spawn **`hardware-product-os:first-principles-architect`** (strictly read-only), front-loading the `design_xray.py` output, the requested scope (`$ARGUMENTS`), and the repo's exact `hardware/`, `mechanical/`, and `product/` file map.

Instruct the challenger to:
1. Interrogate every requirement and legacy habit (delete parts/boards/harnesses before optimizing them).
2. Challenge **PCB architecture** (board count, single-sided vs double-sided, bare SMT vs dev-board modules, ASIC/integrated parts, isolation/EMC/thermal).
3. Challenge **enclosure, sealing & waterproofing** (3D print vs OTS IP65/IP67/DIN + CNC faceplate vs aluminum/molding; O-ring tolerance squeeze & creep; ePTFE breather vents vs full PU potting vs conformal coating; cable wicking, UV, V-0 flammability, condensation/freeze-thaw).
4. Challenge **sensing physics & DFA** (measurement modality, calibration elimination, manual assembly labor bottlenecks).
5. Enforce the **Anti-Noise Law** (max 5–7 proposals, each meeting `>= 20%` COGS / `>= 30%` part-or-labor / `>= 2x` reliability-or-sealing step-change) AND deliver **two concrete blueprints** (Blueprint A: Surgical High-Impact; Blueprint B: Brave Clean-Sheet Ground-Up Redesign) with a cheap physical validation test.

*(If `--commercial` is included, also spawn `hardware-product-os:finance-gtm-analyst` in parallel to model the Blueprint A vs Blueprint B unit-economics & payback delta.)*

## Phase 3: Save & Present Decision Memo

1. Write the consolidated report to `product/reviews/design-challenge-<YYYY-MM-DD>.md`.
2. Present a crisp executive summary highlighting:
   - Top 3 structural taxes exposed by `design_xray.py`
   - Highest-conviction `ADOPT_NOW` vs `ADOPT_FOR_V2` challenges
   - Blueprint A (Surgical) vs Blueprint B (Clean-Sheet Ground-Up) side-by-side comparison table
   - Ask the user which concrete proposal (if any) to execute via `/hardware-product-os:design-change`
