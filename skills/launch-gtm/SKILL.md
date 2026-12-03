---
name: launch-gtm
description: Build commercial unit economics, pricing tiers, competitive positioning, launch channel plan (Tindie/CrowdSupply/direct/B2B), and ready-to-publish storefront & customer documentation.
argument-hint: "[channel: direct | tindie | crowdsupply | b2b]"
triggers:
  - user
---

Invoke **`hardware-product-os:finance-gtm-analyst`** (coordinating with `compliance-legal` for safe claims) to prepare a commercial launch package for `$ARGUMENTS`.

## Steps

1. Read `product/state.yaml`, `product/economics.yaml`, `README.md`, `docs/`, and any market research files.
2. Refresh live competitive benchmarks (EU/LT + global pricing, shipping, included accessories, buyer complaints/reviews).
3. Finalize **SKU & Pricing Architecture** in `product/economics.yaml`:
   - Recommended pilot batch size (e.g. 25 units) and break-even cash requirement.
   - Pricing tiers (e.g., Assembled SELV Unit, Pro Bundle with external antenna/accessories, Bare Dev Kit) showing ex-VAT price, 21% LT VAT retail price, platform/payment fees, landed COGS, and net contribution margin per unit.
4. Generate `product/gtm/launch-plan-<YYYY-MM-DD>.md`:
   - **Ideal Customer Profile & Wedge**: exact buyer problem, why alternatives fail, and quantified ROI.
   - **Demand Validation Before Inventory**: concrete 2-week pre-order / waitlist / community post experiment (Home Assistant community, KNX forums, gate-installer groups, angling groups) with a numeric GO threshold (e.g. >= 20 qualified pre-orders or waitlist signups before ordering 50-unit batch).
   - **Storefront / Product Page Copy**: headline, verified-only specs (zero unverified claims!), "What's in the box", compatibility matrix, wiring/quick-start overview.
   - **Fulfillment, Warranty & Support Operations**: packaging BOM, EU shipping rates, DOA/RMA reserve, firmware update & documentation links.
5. Update `product/state.yaml` with commercial readiness status.
