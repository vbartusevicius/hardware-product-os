---
description: "Mechanical, CadQuery, tolerance stackup, and 3D-print/CNC guardrails"
trigger: glob
globs: "mechanical/**"
---

# Mechanical & Enclosure Guardrails

- Run all CAD builds and tests inside the repository's pinned Docker `cad` container.
- Never trust `heights.default` fallbacks or bounding-box guesses: every component height (including terminal release levers, screw heads, THT solder tails, and plug mating clearance) must trace to a datasheet drawing.
- Verify **both** assembled fit AND collision-free insertion/assembly paths (sliding covers, overhanging terminal blocks, snap tongues, FFC fold direction Type A/B).
- Every exported STL must be watertight and single-solid (unless intentionally multi-piece) with process-appropriate clearances: >= 0.2–0.3 mm FDM sliding clearance, >= 0.6 mm MJF/SLS print gap (`>= 6 mm` plate part spacing for JLC3DP), and `<= 2.5 %` snap-latch strain.
- Never use porous MJF PA12 nylon as a submerged pressure/water boundary; keep acoustic paths unprinted.
- Whenever outer envelope, mounting holes, legends, or connector cutouts change, regenerate fit drawings and verify `mechanical/tests/` passes in full.
