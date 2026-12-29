---
description: "Mechanical, CadQuery, tolerance stackup, and 3D-print/CNC guardrails"
trigger: glob
globs: "mechanical/**"
---

# Mechanical & Enclosure Guardrails

- Run all CAD builds and tests inside the repository's pinned Docker `cad` container.
- Never trust `heights.default` fallbacks or bounding-box guesses: every component height (including terminal release levers, screw heads, THT solder tails, and plug mating clearance) must trace to a datasheet drawing.
- Verify **both** assembled fit AND collision-free insertion/assembly paths (sliding covers, overhanging terminal blocks, snap tongues, FFC fold direction Type A/B).
- Every exported STL/STEP must be watertight and single-solid (`len(Solids()) == 1`, zero floating posts/tabs — verify with `${CLAUDE_PLUGIN_ROOT}/scripts/cad_audit.py`) with process-appropriate clearances: >= 0.2–0.3 mm FDM sliding clearance, >= 0.6 mm MJF/SLS print gap (`>= 6 mm` plate part spacing for JLC3DP), and `<= 2.5 %` snap-latch strain.
- **Load-path & hole-direction proofs:** Every internal PCB must have real mounting holes and continuous rigid standoffs/bosses back to the chassis (zero floating PCBs). Always verify blind mounting holes and thinning recesses with explicit `isInside()` probes on both the target face and opposite wall (`Workplane("XZ")` normal is `-Y`!).
- **Enclosed UI Elements (Buttons, LEDs, Buzzers):**
  - **Buttons must be pressable.** Choose by the distance from the wall to the switch:
    - **Spring tab** (C-shaped living hinge, slot `>= 0.5–0.6 mm`, bending strain `<= 2.5%`, finger bump, plunger ending `0.10–0.20 mm` above the switch): only when its plunger travel is enough. For arm length `a`, plunger length `L` and tab angle `θ` (radians), travel is about `2aθ/3 − Lθ²/2` and the tip moves sideways about `Lθ`. At the allowed strain, travel must be at least the largest gap **plus the datasheet's maximum pretravel**, with the switch height at its minimum. A long plunger on a short arm slides sideways and never presses.
    - **Guided tool hole** (a tube down to the switch, with the tool size stated on the lid or in the guide): when the switch sits too deep for a tab. Never leave a bare cutout over a recessed switch.
    - Test both directions on the finished part: at rest nothing touches the switch at its maximum height, and pressing reaches full pretravel at its minimum height. Repeat the calculation when a button is copied to another case.
  - Enclose user-facing SMD/RGB LEDs behind **opaque cylindrical light-baffle tubes** (`>= 0.6 mm` wall, starting `>= 0.15 mm` above the LED package top) terminating at a **thin translucent diffuser skin (`0.35–0.50 mm`)** in the outer wall to prevent cross-bleed and dust/moisture ingress.
  - Sync buzzer acoustic features, LED baffles, and button spring plungers directly to locked PCB coordinates from `spec.yaml`/`layout_zones.yaml` and verify alignment in automated CAD tests. For dust/automotive enclosures, prefer a **sealed blind thinned roof diaphragm (`~0.8–1.0 mm`)** over an internal piezo buzzer instead of cutting open top-face grills/slots that admit dust and moisture.
  - **Flush Edge Connectors (USB-C, etc.):** Position edge-mounted receptacles so their mating metal shell overhangs the PCB edge into the enclosure wall cutout and terminates **flush (`±0.2 mm`) with the outer enclosure face**, so short-barrel cables mate reliably without hitting the enclosure wall.
- **Waterproof pressure support:** Never use porous MJF PA12 nylon as a submerged pressure/water boundary; require a 360° front seating ledge (`pkt > bay` on both X and Y), `>= 2.0 mm` O-ring bay land with zero intersecting screws, and positive compression backing (rear retainer plate + rigid standoff columns) behind submerged acoustic/sensor plates.
- **Openings stay open:** For every opening a cable, plug, light, sound, air or tool passes, test on the finished part that a body of that size goes all the way through. Checking the rim or the cut is not enough: a later feature can close the opening again. After any change to a solid, run the wall thickness test before a long build.
- **Tests must be able to fail:** Measure the exported part, not the constants that built it. Show each new fit test failing once on a deliberately broken copy.
- **Fasteners reach:** For every screw, test on the exported parts that the head fits its seat, the shank passes, the tip engages at least 0.8 of the nut or insert and does not stick out, and the largest standard nut fits its pocket. The length in the spec, the parts list and the CAD must be one value.
- **Exploded render:** Every released enclosure has `renders/exploded.png`: fasteners, each printed part and the real board (from its STEP file), in assembly order. The CAD test requires the file. Draw boards in enclosure renders with `boardkit.board_model` (`cad` image), which keeps the parts' colours and refuses a mirrored placement; never draw a board as a plain box.
- **Drawing quality:** Whenever outer envelope, mounting holes, legends, seals, or connector cutouts change, regenerate drawings in the same change (`mechanical/tests/test_drawings.py`). Use color-coded HLR SVGs with legends (never plain black wireframes) and verify zero overlapping `<text>` labels (`${CLAUDE_PLUGIN_ROOT}/scripts/cad_audit.py --check-svg`).
