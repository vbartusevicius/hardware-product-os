---
description: "Embedded firmware, DSP, FPGA, and Web UI guardrails"
trigger: glob
globs: "{src,lib,firmware,gateway,dsp,fpga}/**"
---

# Firmware, DSP & FPGA Guardrails

- Keep composition roots (`main.cpp`, `Application.cpp`) strictly wiring-only — zero business logic or hidden file-scope mutable globals.
- Pin maps must match `hardware/product/spec.yaml` (`derived.mcu_pins`) — never hard-code mismatched GPIOs or `FW_VERSION`.
- Never hand-edit generated embedded web assets (`WebAssets.h`, `WebAssets.hpp`) or `BuildVersion.h`; edit source HTML/CSS/JS and run the pack script.
- Keep core domain/DSP logic hardware-independent so native host unit tests (`pio test -e native`, `native_sanitized`, pytest/cocotb/Verilator) exercise the exact production code.
- Preserve backwards compatibility on Home Assistant `objectId` / `uniqueSuffix`, wire protocols, and NVS persistence schemas unless performing an explicit versioned migration.
- Never claim real-hardware timing, RF, ETS, or acoustic validation from native/lab simulators alone.
