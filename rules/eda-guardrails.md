---
description: "EDA, PCB layout, routing, SPICE, and BOM guardrails"
trigger: glob
globs: "hardware/**"
---

# EDA & PCB Guardrails

- Run all EDA tools (`gen_circuits.py`, `layout.py`, `placer.py`, `release.py`, `pytest`) inside the repository's pinned Docker `eda`/`pcb` container — never rely on host KiCad/SKiDL installs.
- Treat `hardware/product/spec.yaml` as single source of truth. Never hand-maintain passive coordinate tables; keep `layout_*.yaml` limited to mechanical anchors, keepouts, height limits, and functional zones.
- Ignore `fastroute`'s exit code (it exits `0` even with unrouted connections). Routing passes ONLY when `kicad-cli pcb drc` reports 0 new errors AND `pcbnew` connectivity reports 0 unrouted connections.
- Always run generator-independent verification gates (`test_pinout_chirality_polarity.py` / `test_independent_pinout.py` and `test_copper_spice.py` / `test_end_to_end_spice.py`) after any circuit or layout edit.
- Every new BOM part must carry MPN, Manufacturer, LCSC (if SMT) + >= 2 distributor SKUs for critical/long-lead parts, real datasheet height, and verified pinout chirality.
- Check whether any added part increases JLCPCB Extended-part feeder count or introduces a single-source bottleneck; update `product/economics.yaml` when BOM cost shifts by > EUR 0.50/unit.
