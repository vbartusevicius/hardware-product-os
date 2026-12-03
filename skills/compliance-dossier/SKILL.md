---
name: compliance-dossier
description: Build the EU/global regulatory compliance roadmap, Technical Construction File skeleton, OSS license compliance checklist, and pre-compliance/accredited test-lab RFQ.
argument-hint: "[target-market, default EU]"
triggers:
  - user
---

Invoke **`hardware-product-os:compliance-legal`** to assess and document everything required to legally sell this product in `$ARGUMENTS` (default: `EU / EEA`).

## Steps

1. Inspect `hardware/product/spec.yaml`, BOMs, `AGENTS.md`, `LICENSE.md`, and `product/state.yaml` to identify:
   - Voltage domains (SELV vs. 230 VAC mains vs. 50–200 Vpp HV)
   - Radio transmitters (ESP32-C6 Wi-Fi/BLE/Zigbee, Wi-Fi 6 AP bridge, external vs. PCB antenna!)
   - Protocols & trademarks (KNX, DALI-2, Home Assistant, Wiegand, proprietary vendor compatibility)
   - Enclosure materials (flammability UL94 V-0 if mains, UV/IP65/IP68 rating)
   - Open-source licenses (GPL-3.0, CERN-OHL-P, MIT, CC-BY-NC-SA exclusions)
2. Produce `product/compliance/dossier-<YYYY-MM-DD>.md` containing:
   - **Directive & Standard Matrix** (RED, EMC, LVD, RoHS, WEEE, GPSR, Battery Reg) with applicability, specific harmonized standards, and whether each is a hard sales blocker.
   - **SKU Simplification Levers**: concrete design/scope moves that cut compliance cost by 50%+ (e.g., SELV-only v1 SKU, pre-certified module antenna rules, kit vs. finished appliance distinction).
   - **Technical Construction File (TCF) Checklist**: every document required on file for 10 years (schematics, BOM RoHS declarations, risk assessment, EU DoC template, user/safety manual, label artwork with CE/WEEE/model/manufacturer address).
   - **Pre-Compliance & Accredited Lab RFQ**: exact test scope and estimated budget (EUR) to send to EU test houses.
   - **OSS & Trademark Action Items**: concrete obligations (e.g. GPL source offer, license notice file, trademark-safe naming).
3. Update `product/state.yaml` with compliance blockers and estimated certification NRE in `product/economics.yaml`.
