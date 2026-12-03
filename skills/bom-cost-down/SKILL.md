---
name: bom-cost-down
description: Autonomous DFM & COGS optimization loop. Eliminates JLCPCB Extended feeder fees, single-source bottlenecks, and expensive hand-fit labor while preserving electrical/SPICE and mechanical fit.
argument-hint: "[--target-cogs EUR] [--qty 50|100|500] [--apply]"
triggers:
  - user
---

Run a structured **DFM & BOM Cost-Down** analysis for this repository (`$ARGUMENTS`; default: analyze-only targeting `qty=100` unless `--apply` is specified).

## Steps

1. Read `product/economics.yaml`, all BOM/order CSVs (`*_bom_jlc.csv`, `order_lcsc.csv`, `order_elsewhere.csv`, `assembly_parts.yaml`, `*_external_bom.csv`), and `hardware/product/spec.yaml`.
2. Delegate BOM pricing & alternate lookup to **`hardware-product-os:supply-chain-buyer`**:
   - Rank top 10 cost drivers across SMT parts, JLCPCB Extended feeder fees ($3/unique part), hand-fit modules (e.g. socketed XIAO, TRACO/RECOM converters, terminal blocks), and enclosure cost (JLC3DP vs off-the-shelf/molding).
   - Identify every Extended passive/discrete that has a **JLCPCB Basic** equivalent with identical or better ratings.
   - Identify single-source parts and propose dual-sourced drop-in alternates.
3. For each top candidate change, delegate feasibility checks to **`hardware-product-os:ee-designer`** and **`hardware-product-os:mech-designer`**:
   - Verify datasheet abs-max, thermal/power margins, footprint compatibility, SPICE behavior, and 3D height/enclosure clearance.
4. Delegate commercial impact modeling to **`hardware-product-os:finance-gtm-analyst`**:
   - Compute exact EUR saved per unit at qty 5 / 25 / 100 / 500, assembly-minute reduction, and resulting Gross Margin % lift.
5. If `--apply` was passed and the user approved the selected swaps, invoke `/hardware-product-os:design-change` to execute the approved swaps cleanly and re-run all verification gates.

## Output

Deliver a ranked **Cost-Down Roadmap**:
- **Quick Wins (Zero Respin / Basic-Library Swaps)**: exact MPN/LCSC before -> after, EUR saved
- **Rev-B Volume Wins (Module -> Bare IC / Enclosure Optimization)**: engineering effort vs. EUR saved @ qty 100/500
- **Before vs. After Economics Table** (COGS & Gross Margin % across qty 5 / 25 / 100 / 500)
