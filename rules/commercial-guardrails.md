---
description: "Commercial, unit-economics, procurement, and compliance guardrails"
trigger: glob
globs: "{product,docs/market}/**"
---

# Commercial & Compliance Guardrails

- Every numeric claim (BOM price, distributor stock, competitor retail price, shipping/VAT, certification quote, margin %) must cite its source (URL + date, committed script, or vendor quote) or be explicitly marked `(est.)`.
- Compute landed COGS across at least three volume tiers (`qty_5`, `qty_50`, `qty_500`), explicitly separating: bare PCB, SMT parts, JLCPCB setup + Extended feeder fees, hand-fit parts, enclosure/machining, fasteners/packaging, assembly + test labor, yield/scrap allowance (5–10%), and inbound freight/duties. Actively drive JLCPCB Extended part counts down from Day 1 by defaulting commodity passives, diodes, small-signal FETs, and standard flash to JLCPCB **Basic** parts (`$0` feeder fee).
- Hardware gross margin target for sustainable commercial sales: **>= 55% direct-to-consumer** (ex-VAT) and **>= 65–70% if selling via distributors/resellers**. Flag any SKU below 45% as a commercial `RISK` or `FAIL`.
- Never claim CE, RED, LVD, EMC, KNX, DALI-2, or IP68 certification without lab test reports and signed EU Declaration of Conformity.
- Flag OSS license obligations (e.g., GPL-3.0 firmware source distribution, CERN-OHL-P hardware notices, CC-BY-NC-SA exclusions) before commercializing.
