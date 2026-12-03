---
description: "Mechanical, CadQuery, tolerance stackup, and 3D-print/CNC guardrails"
trigger: glob
globs: "mechanical/**"
---

# Mechanical & Enclosure Guardrails

- Run all CAD builds and tests inside the repository's pinned Docker `cad` container.
- Never trust `heights.default` fallbacks or bounding-box guesses: every component height (including terminal release levers, screw heads, THT solder tails, and plug mating clearance) must trace to a datasheet drawing.
- Verify **both** assembled fit AND collision-free insertion/assembly paths (sliding covers, overhanging terminal blocks, snap tongues, FFC fold direction Type A/B).
- Every exported STL/STEP must be watertight and single-solid (`len(Solids()) == 1`, zero floating posts/tabs — verify with `scripts/cad_audit.py`) with process-appropriate clearances: >= 0.2–0.3 mm FDM sliding clearance, >= 0.6 mm MJF/SLS print gap (`>= 6 mm` plate part spacing for JLC3DP), and `<= 2.5 %` snap-latch strain.
- **Load-path & hole-direction proofs:** Every internal PCB must have real mounting holes and continuous rigid standoffs/bosses back to the chassis (zero floating PCBs). Always verify blind mounting holes and thinning recesses with explicit `isInside()` probes on both the target face and opposite wall (`Workplane("XZ")` normal is `-Y`!).
- **Waterproof pressure support:** Never use porous MJF PA12 nylon as a submerged pressure/water boundary; require a 360° front seating ledge (`pkt > bay` on both X and Y), `>= 2.0 mm` O-ring bay land with zero intersecting screws, and positive compression backing (rear retainer plate + rigid standoff columns) behind submerged acoustic/sensor plates.
- **Drawing quality:** Whenever outer envelope, mounting holes, legends, seals, or connector cutouts change, regenerate drawings in the same change (`mechanical/tests/test_drawings.py`). Use color-coded HLR SVGs with legends (never plain black wireframes) and verify zero overlapping `<text>` labels (`scripts/cad_audit.py --check-svg`).
