---
name: design-change
description: Cross-domain Engineering Change Order (ECO) orchestrator. Propagates a hardware, mechanical, or firmware change across EE -> Mech -> FW -> Verification -> BOM/Margin impact in one governed flow.
argument-hint: "<short ECO description>"
triggers:
  - user
---

Execute a disciplined cross-domain **Engineering Change Order (ECO)** for: `$ARGUMENTS`.

## Step 1: Impact Analysis (Before Editing)

Read `product/state.yaml`, `product/economics.yaml`, `hardware/product/spec.yaml` (if present), and map which domains are affected:
- Electrical / PCB (`hardware/`)
- Mechanical / Enclosure (`mechanical/`)
- Firmware / DSP / FPGA / ETS (`src/`, `firmware/`, `gateway/`, `dsp/`, `fpga/`, `knxprod/`)
- Supply Chain / BOM Cost (`product/economics.yaml`)
- Compliance / Safety (mains/HV/RF/isolation/enclosure rating)

Present a 5-line impact plan and confirm no gate rules are weakened.

## Step 2: Sequenced Domain Execution

Delegate to specialist subagents only for impacted domains, passing exact interface contracts (changed pin maps, component heights, connector XY coordinates, MPNs):

1. **`hardware-product-os:ee-designer`** (if electrical/PCB impacted):
   - Update SKiDL/spec/layout -> regenerate -> place and route with `/hardware-product-os:route-board` -> verify 0 DRC / 0 unrouted + `test_pinout_*` + `test_copper_spice` + JLC check.
2. **`hardware-product-os:mech-designer`** (if outline/heights/connectors/legends impacted):
   - Update CadQuery parameters/legends -> rebuild STLs/STEPs/renders -> verify `mechanical/tests/` (solid fit, insertion paths, print rules).
3. **`hardware-product-os:fw-dsp-engineer`** (if pin map/peripherals/protocol/UI impacted):
   - Sync pin maps/drivers/UI -> run native + sanitized tests + target build + lint.
4. **`hardware-product-os:supply-chain-buyer`** & **`hardware-product-os:finance-gtm-analyst`**:
   - Compute exact delta in Extended feeder fees, landed COGS @ 5/50/500, and gross margin %; update `product/economics.yaml`.

## Step 3: ECO Summary

Report:
- Files changed per domain
- Verification pass/fail evidence (never fake green)
- Mechanical/electrical/firmware interface sync confirmation
- Unit-cost & margin delta (EUR/unit and % points)
- `/hardware-product-os:check` result, and whether a fresh `/hardware-product-os:check order` is required before ordering
