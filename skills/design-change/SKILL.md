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

Then settle the facts, because a wrong one costs a full round of routing, building and checking:

1. **Sources first.** For every part that moves, turns or changes, read its datasheet pages on orientation, layout and keep-out areas. If two sources disagree, settle it before editing, or keep the design valid for both.
2. **Old values.** Search the whole repository (documents, firmware, spec, silkscreen, tests) for every pin number, dimension, name and part number that changes. Each place found belongs to the change.
3. **Both sides.** List what is on the other side of the board, in the way of cables, tools and screws, and what depends on the old position.
4. **Need, not edit.** Write down what the user must be able to do afterwards (the cable passes, the wire enters from outside, the heading is right on a leaning mast). Test that, with values from the datasheet and not from the code or from your own change. See the test fail before the fix.

Present a 5-line impact plan and confirm no gate rules are weakened. For a change to a pinout, a sensor's orientation, the supply path or a seal, have `hardware-product-os:adversarial-hw-auditor` check the plan before anything is routed or built.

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

Fix only the listed faults. Report other improvements instead of adding them to the change.

Report:
- Files changed per domain
- Verification pass/fail evidence (never fake green)
- Mechanical/electrical/firmware interface sync confirmation
- Unit-cost & margin delta (EUR/unit and % points)
- `/hardware-product-os:check` result, and whether a fresh `/hardware-product-os:check order` is required before ordering
