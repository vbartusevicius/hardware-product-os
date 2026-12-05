---
description: "EDA, PCB layout, routing, SPICE, and BOM guardrails"
trigger: glob
globs: "hardware/**"
---

# EDA & PCB Guardrails

- Run all EDA tools (`gen_circuits.py`, `layout.py`, `place_cpsat.py`, `release.py`, `pytest`) inside the repository's pinned multi-arch Docker `eda` container — never rely on host KiCad/SKiDL installs.
- **Native KiCad 10 + FastRoute Docker standard:** Because official `kicad/kicad:10.0` Docker Hub images are `amd64`-only, build multi-arch `docker/eda/Dockerfile` with `FROM kicad/kicad:10.0 AS base-amd64` and `FROM ubuntu:24.04 AS base-arm64` + `ppa:kicad/kicad-10.0-releases` (`kicad=10.0.8~ubuntu24.04.1`, `kicad-footprints`, `kicad-symbols`, `ngspice`) plus SHA-256 verified `fastroute` (`parisxmas/fastroute` v0.1.14, native `amd64` & `arm64`), `skidl==2.3.0`, `kinet2pcb==1.1.4`, `ortools==9.15.6755`, and `shapely==2.1.1`. Never fall back to Rosetta `amd64` emulation or FreeRouting when native `fastroute` + KiCad 10 work natively on Apple Silicon.
- Treat `hardware/product/spec.yaml` as single source of truth. Never hand-maintain passive coordinate tables; keep `layout_*.yaml` limited to mechanical anchors, keepouts, height limits, and functional zones.
- **Placement:** Use a deterministic 2-stage **Google OR-Tools CP-SAT** integer placer (`ortools.sat.python.cp_model`, `AddNoOverlap2D` on `F.Cu`, `B.Cu`, and THT/EP cross-face shadows; L1 Manhattan HPWL minimization via `AddAbsEquality`; Stage 1 = anchors + ICs, Stage 2 = batched 2-pin passives hugging parent IC pins with escape halos) — never ad-hoc spiral placement.
- **Routing & Post-Route Copper Hygiene:**
  - Export Specctra DSN **without** unfilled pours as DSN planes (route `GND` as an ordinary net, pour `In1.Cu` GND after SES import, then run `prune_ground_tracks` to drop redundant GND tracks already bridged by pours).
  - Run multi-attempt `fastroute` (`--max-time`, `--router.fanout.enabled=false`, `--router.min_trace_width_um=<fab_min_um>`) and keep the board with the fewest DRC errors + open connections. Ignore `fastroute`'s exit code (it exits `0` even with unrouted connections). Routing passes ONLY when `kicad-cli pcb drc` reports 0 new errors AND `pcbnew` connectivity reports 0 unrouted connections (`GetUnconnectedCount(False)`).
  - Run post-route copper cleanup after SES import: **track joint cleanup** (`clean_planar_tracks`, `seat_track_ends`, `remove_dead_ends` — keeping removed `PCB_TRACK` proxies in a module-level `_DETACHED` list for KiCad 10 SWIG safety), **DRC-safe octilinear `0°/45°/90°` smoothing** (`track_smoother`), and **power track widening** (`widen_thin_tracks`) away from fine-pitch courtyards.
- Always run generator-independent verification gates (`test_pinout_chirality_polarity.py` / `test_independent_pinout.py`, `test_track_joints.py`, and `test_copper_spice.py` / `test_end_to_end_spice.py`) after any circuit or layout edit.
- Every new BOM part must carry MPN, Manufacturer, LCSC (if SMT) + >= 2 distributor SKUs for critical/long-lead parts, real datasheet height, and verified pinout chirality.
- Check whether any added part increases JLCPCB Extended-part feeder count or introduces a single-source bottleneck; update `product/economics.yaml` when BOM cost shifts by > EUR 0.50/unit.
