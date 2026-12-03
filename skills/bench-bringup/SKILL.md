---
name: bench-bringup
description: Generate EVT/DVT physical bring-up checklists, EOL production test plans, or ingest real hardware measurements into bench/results/ to verify and close stage-gate criteria.
argument-hint: "[plan | ingest <data-path> | eol-jig]"
triggers:
  - user
---

Drive physical hardware validation through **`hardware-product-os:bench-test-engineer`** for `$ARGUMENTS` (default: `plan`).

## Modes

### 1. `plan` (Before or when EVT/DVT boards arrive)
Generate `bench/bringup-<variant>.md` tailored to this repository's exact rails, ICs, connectors, and open review findings:
- **Stage 0 (Unpowered)**: visual inspection (polarity marks, solder bridges, rotated parts), ohmmeter rail-to-GND & isolation checks (exact expected resistance/capacitance signatures).
- **Stage 1 (Current-Limited Power-Up)**: exact bench PSU voltage & current limit (`I_lim`), no-load quiescent current window, rail voltage table (`+24V`, `+5V`, `+3V3`, `+3V3_TRX`, HV rails), thermal hot-spot checks.
- **Stage 2 (Flash & Core Bring-Up)**: USB-C flash command (`usb-flash-firmware.bin` / `firmware-full-usb.bin`), serial boot log assertions, Wi-Fi/OLED/LED/button verification.
- **Stage 3 (Functional & Worst-Case Stress)**: explicitly tests EVERY open bench item from `product/reviews/` and `AGENTS.md` (e.g., WiFi TX peak brownout, relay/inductive kickback, opto edge timing on scope, ETS import, acoustic tank echoes, thermal soak).

### 2. `ingest <data-path>` (After running physical tests)
- Parse logs/CSVs/scope/NanoVNA captures from `<data-path>`.
- Create `bench/results/<YYYY-MM-DD>-<test-name>/` with `manifest.yaml` (date, board serial/rev, ambient/water temp, instruments, SHA-256), analysis script, and `summary.md` comparing **measured vs. predicted** with quantitative PASS/FAIL per requirement ID.
- Update `product/state.yaml` gate criteria with the committed evidence path. Never mark a criterion passed if any measurement is out of spec.

### 3. `eol-jig` (Preparing for qty >= 20 pilot manufacturing)
- Design a repeatable `< 60 s/unit` End-of-Line factory test script (flashing + serial/MAC capture + automated hardware self-test + pass/fail label print) and mechanical pogo-pin fixture requirements with `hardware-product-os:mech-designer` and `hardware-product-os:fw-dsp-engineer`.
