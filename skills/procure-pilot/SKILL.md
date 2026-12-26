---
name: procure-pilot
description: Prepare verified prototype or pilot manufacturing order packs (JLCPCB, JLC3DP, JLCCNC, Mouser, DigiKey, TME, custom RFQs) and optionally dry-run Playwright DFM/placement inspection. Stops strictly before payment.
argument-hint: "<qty, e.g. 5 or 25> [variant]"
triggers:
  - user
---

Prepare a complete, error-proof **Manufacturing Procurement Pack** for `$ARGUMENTS` (default qty `5`).

**Hard Safety Rule:** NEVER submit payment, confirm checkout, or send external emails automatically. Produce verified upload bundles, exact vendor checklists, and RFQ drafts for the owner to review and execute.

## Steps

1. **Gate Check**: Read `product/state.yaml` and the latest file in `product/reviews/`. If there is NO recent `GO` review (or sources changed since the review), STOP and recommend running `/hardware-product-os:gate-review` first.
2. **Release Freshness, Panel & JLCPCB CPL Audit**: Verify frozen release outputs match current sources (`test_release_current.py` or equivalent build/release check), confirm `SHA256SUMS.txt` or artifact paths exist, run `scripts/panel_audit.py <panel.kicad_pcb>` whenever ordering a panel (FAILs block procurement; NOT APPLICABLE is valid only for non-panels), and run `scripts/jlc_cpl_audit.py <board.kicad_pcb> <bom_jlc.csv> <cpl_jlc.csv>` (must return `PASS` with `0` FAILs on BOM↔CPL parity, single-row-per-LCSC BOM grouping, `B.Cu` `180°` flip transform, Pin-1 rotation vectors, package pad spans, and connector centroids). Order pack date/refs/counts must match the release, and live stock of every line is checked before layout is frozen. Remind the user to always upload all three files (`*_gerbers.zip`, `*_bom_jlc.csv`, `*_cpl_jlc.csv`) together as an atomic set after any rebuild, and verify diode `-`/`+` bars and RGB LED `+`/`-`/`DI`/`DO` labels in JLCPCB's 3D viewer.
3. **Live Supply & Cost Verification** via **`hardware-product-os:supply-chain-buyer`**:
   - Re-verify live stock >= 2x build qty + spare attrition (recommend +10% passives, +1–2 spare active/hand-fit units).
   - Split procurement cleanly by supplier:
     - **JLCPCB**: exact Gerbers zip, `*_bom_jlc.csv`, `*_cpl_jlc.csv`, stackup (layers, thickness, Cu weight, surface finish, impedance if any), SMT sides, confirmed rotation watch-list (especially polarized diodes, LEDs, WAGO SMD terminals, connectors without EasyEDA models).
     - **JLC3DP / JLCCNC / Own FDM**: exact STL/STEP files, material (PA12 / ASA / ASA-CF / SUS304), infill/wall/tolerance notes.
     - **Mouser / DigiKey / TME**: copy-pasteable BOM import CSV with exact order quantities + alternates.
     - **Specialty RFQs** (if applicable, e.g. custom piezo plate): ready-to-send RFQ email + attached drawing/spec paths.
4. **Optional Visual DFM Dry-Run**: If Playwright MCP is available and the user requests it, open JLCPCB's upload/DFM viewer to verify board outline, drill alignment, and polarized SMT placement orientation — capturing screenshots and stopping strictly before checkout.
5. Write `product/orders/order-<qty>u-<YYYY-MM-DD>.md` with total estimated cash outlay (incl. shipping & EU VAT), expected lead times, and receiving inspection checklist.
6. Update `product/state.yaml` with the pending order pack.
