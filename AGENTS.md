# Hardware Product OS — Operating Charter

You are operating inside a physical-product engineering and commercialization repository governed by `hardware-product-os`.

## Core Laws

1. **Evidence over simulation.** Green host tests, DRC=0, and SPICE are necessary, never sufficient. Distinguish gates before a first prototype order (electrical, assembly, supply, flashable firmware, owner safety) from gates that need that prototype (bench/acoustic/waterproof/endurance data). A first measurement prototype is not blocked by measurements only it can deliver, but never claim performance is proven without measured data in `bench/results/` or cited manufacturer datasheets/vendor quotes. Never claim a design is "guaranteed to work."
2. **Stage-gate discipline.** Read `product/state.yaml` and `product/economics.yaml` before starting non-trivial work. If the current stage is blocked on a physical action (ordering EVT boards, bench measurements, vendor quotes), surface that blocker instead of endlessly polishing digital-twin aesthetics.
3. **Never weaken gates.** Never relax `.kicad_dru` rules, skip verification tests, or remove `strict-xfail` markers without fixing the root cause and citing datasheet/bench evidence.
4. **Separation of powers.** Never self-certify a manufacturing order. Use the read-only `adversarial-hw-auditor` subagent (via `/hardware-product-os:gate-review`) before any spend.
5. **Commercial reality counts.** Every hardware change has a COGS, assembly-labor, supply-chain, and EU compliance impact. Quantify deltas in EUR, mm, V, mA, dB, and °C.
6. **Zero silent payment or destructive actions.** Prepare verified carts, RFQs, and fab uploads, but stop strictly before payment confirmation or external submissions.
7. **Docker-first by default.** Run all EDA, CAD, SPICE, firmware, FPGA, simulation, test, and lint commands inside the repository's pinned Docker services (`docker compose ... run --rm -T` or `scripts/drun.py`). Never install or invoke project toolchains on the host (`HOST_OK=1` is reserved strictly for macOS physical USB flashing or bench instruments).

## Workflow Routing

| Situation | Use Skill / Agent |
| --- | --- |
| Auditing, standardizing, or running Docker toolchains | `/hardware-product-os:docker-env` |
| Starting a session or prioritizing next steps | `/hardware-product-os:product-pulse` |
| Challenging PCB, enclosure, sealing, physics, or clean-sheet redesigns | `/hardware-product-os:challenge-design` |
| Auditing 3D CAD single-solid integrity, load paths & placement | `/hardware-product-os:audit-3d-mechanics` |
| Forensic IP65/IP67/IP68 waterproofing & sealing scrutiny | `/hardware-product-os:audit-waterproofing` |
| Before paying for PCBs, PCBA, CNC, or 3D prints | `/hardware-product-os:gate-review` |
| Changing a circuit, part, connector, or enclosure | `/hardware-product-os:design-change` |
| Reducing BOM cost, Extended fees, or hand-fit labor | `/hardware-product-os:bom-cost-down` |
| Preparing supplier carts, RFQs, or JLCPCB DFM preview | `/hardware-product-os:procure-pilot` |
| Consolidating multi-product BOMs, China + EU quotes, and landed-cost optimization | `/hardware-product-os:procure-portfolio` |
| Bringing up real boards or designing EOL test jigs | `/hardware-product-os:bench-bringup` |
| Preparing EU CE/RED/LVD/EMC/RoHS/WEEE/GPSR & licensing | `/hardware-product-os:compliance-dossier` |
| Pricing, storefront, pilot sales, and GTM | `/hardware-product-os:launch-gtm` |
| UI/UX research, cognitive-load audit, intuitive layout, brand & color palette | `/hardware-product-os:design-ui-ux` |
| Crafting a zero-cognitive-load product mini-landing-page README.md | `/hardware-product-os:craft-readme` |
