---
name: audit-waterproofing
description: High-scrutiny forensic waterproofing & environmental sealing audit (IP65/IP67/IP68/submerged/outdoor). Spawns the read-only sealing-waterproofing-engineer to inspect every joint, O-ring stackup, FDM/MJF porosity, PZT/sensor potting slot, CTE shear, and cable penetration.
argument-hint: "[variant or enclosure dir]"
triggers:
  - user
  - model
---

Run a **Forensic Waterproofing & Sealing Audit** for `$ARGUMENTS`.

## Steps

1. Run `scripts/cad_audit.py` inside the repo's Docker `cad` container on the target enclosure STEP files to establish baseline single-solid, clearance, and interference data.
2. Spawn **`hardware-product-os:sealing-waterproofing-engineer`** (STRICTLY READ-ONLY), providing:
   - Exact CAD source files (`mechanical/**`), specs (`hardware/product/spec.yaml`, `docs/acoustic-stack.md`, `docs/rfq-*.md`, `docs/mechanical-fixing.md`, `docs/building.md`), and the `cad_audit.py` output.
   - Instruct it to verify EVERY leak path mathematically:
     1. Wall permeability (FDM ASA / PETG vs MJF PA12 vs CNC Al)
     2. O-ring worst-case squeeze, groove fill, mating surface finish (`Ra`), land width to interior bay, and screw-to-groove clearance
     3. Transducer / PZT / PVDF / window / datum-plate retention ledge, potting path, back-side moisture barrier, and CTE thermal-cycle shear
     4. Cable glands, locknut bay clearance, wire capillary wicking, blind-hole breakthrough
     5. Hydrostatic deflection & pressure-pot / thermal-cycle / `500 VDC` IR bench test plan
3. Write the findings to `product/reviews/waterproofing-audit-<YYYY-MM-DD>.md` with **`WATERTIGHT_GO` / `CONDITIONAL_FIX` / `WILL_LEAK_FAIL`** verdict and concrete mechanical fixes.
