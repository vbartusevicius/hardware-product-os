---
name: audit-3d-mechanics
description: High-scrutiny 3D CAD placement, single-solid, load-path, and assembly reasoning audit. Runs scripts/cad_audit.py inside Docker cad and verifies zero floating parts, 6-DOF PCB retention, keepout clearance, and fastener tool access.
argument-hint: "[step_dir, e.g. build/mechanical/mimo-4x64 or hardware/releases/v1/enclosure]"
triggers:
  - user
  - model
---

Run a rigorous **3D Mechanical Placement & Load-Path Audit** on `$ARGUMENTS`.

## Steps

1. **Run Quantitative 3D & Drawing Audits:**
   - Inside Docker `cad` (STEP single-solid, interference, attachment load-path graph):
     ```bash
     docker compose run --rm -T -v "${CLAUDE_PLUGIN_ROOT}/scripts:/audit:ro" cad /audit/cad_audit.py <step_dir>
     ```
   - On engineering drawings (zero overlapping `<text>` labels):
     ```bash
     python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cad_audit.py" --check-svg <drawings_dir>
     ```
2. **Inspect CAD Source & Assembly Reasoning** (using `hardware-product-os:adversarial-hw-auditor` or `hardware-product-os:mech-designer`):
   - **Single-solid integrity:** Every manufactured part MUST have `solid_count == 1`. Any `solid_count > 1` (floating posts, unattached tabs, loose ribs) is an immediate **`FAIL`**.
   - **Physical load-path graph:** Trace EVERY internal PCB, sensor, transducer, battery, and connector back to the main chassis via a real physical attachment (wall-tied boss, metal standoff, 360° ledge, snap, or mated B2B header). Flag every floating or friction-only part as **`FAIL`**.
   - **Functional keepout check:** Verify no boss, screw, or standoff lands inside an acoustic decoupling moat, O-ring groove, RF antenna keepout, or solder-tail zone.
   - **Fastener & insertion reasoning:** Check wall thickness around heat-set inserts/holes (`>= 2.0 mm`), screwdriver access from the open assembly face, 6-DOF retention, and collision-free insertion sweep.
3. **Report Verdict:** PASS / RISK / FAIL table with exact coordinates (`mm`), solid counts, overlap volumes (`mm³`), and concrete CAD fixes.
