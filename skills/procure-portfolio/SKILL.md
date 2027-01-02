---
name: procure-portfolio
description: Multi-product hardware procurement optimizer — consolidates Gerbers, BOMs, CPLs, STLs, STEPs, and external parts across multiple repos; runs live China + EU Playwright vendor quotes (JLCPCB, LCSC, PCBWay, AISLER, Eurocircuits, JLC3DP, JLCCNC, Craftcloud, TME); compares PCBA vs manual soldering with post-July-2026 EU VAT/customs/brokerage math; or, for hand soldering, merges the parts of all projects into one cheapest, complete order with a file to upload per shop (LCSC, DigiKey, Mouser). Stops strictly before payment.
argument-hint: "[hand-solder] <boards of each project, e.g. 2> <repo1> <repo2> ..."
triggers:
  - user
---

Run a complete, evidence-backed **Multi-Product Hardware Procurement & Landed-Cost Optimization** across multiple hardware repositories for `$ARGUMENTS`.

**Number of boards:** the number in the arguments is how many complete units of every project to build. Pass it as `--sets` (hand soldering) or `--qty` (all other steps), and name it in the report. Without a number, use 1 for hand soldering and 5 otherwise, and say so. Bare boards have their own minimum (5 at JLCPCB), so order parts for the number wanted, not for the spare boards.

**Hard Safety Rule:** NEVER submit payment, confirm checkout, or send external RFQs/emails automatically. Always stop strictly before payment confirmation, and never self-certify a build — require `/hardware-product-os:check order` before spending.

## Hand soldering: one parts order for all projects

When the user solders the boards and only needs the parts, do this section instead of the steps below.

1. Write a choices file, `choices.csv`. It says what replaces a part that LCSC does not have, and where to buy each part that LCSC does not sell:

   | Column | Content |
   | --- | --- |
   | `Part` | the LCSC number, or the first words of the `Part` text in `order_elsewhere.csv` |
   | `Shop` | `LCSC`, `DigiKey`, `Mouser`, `AliExpress`, `Local shops`, ... |
   | `Order number` | what to order there |
   | `Pieces per part` | empty = 1 |
   | `Unit EUR (est.)` | the price without VAT, empty if unknown (LCSC prices are read live) |
   | `Reason` | why this part may replace the original |
   | `Minimum order` | optional column: the smallest quantity the shop sells, for the whole order (LCSC minimums are read live) |
   | `Same part` | optional column: `yes` when another shop sells the original part itself, so nothing is replaced |

   Several rows with the same `Part` split a kit over several shops.
2. Build the order, with today's exchange rate. `<N>` is the number of boards from the arguments. Run it once more for `N + 1`, to show what an extra set costs:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hand_solder_order.py" --sets <N> --choices choices.csv --usd-eur <rate> --out <dir> <repo1> <repo2> ...
   ```

   It picks the quantity with the lowest line total, adds spares of parts below USD 0.10, and writes `upload_<shop>.csv`, `lcsc_details.csv`, `summary.json`, `where_used.csv` (project, board and designator of every part) and `replacements.csv` (the same, only for replaced parts and for original parts from another shop).
3. Clear every line under `problems`; the order is incomplete until the script ends with exit code 0. A replacement keeps value, size, tolerance, voltage and current rating, and footprint. For a part that is not a plain resistor or capacitor, compare both datasheets. The user approves every replacement.
4. Make it cheaper:
   - Customs fees count tariff categories, not parts. Put everything LCSC sells in **one parcel above EUR 150**: no EUR 3 duty per category. Never split it.
   - Put the rest in **one** DigiKey or Mouser order of EUR 75 or more: free shipping to Lithuania, customs included.
   - Look in `lcsc_details.csv` for lines where a large minimum quantity costs more than another shop's single piece.
   - LCSC can ship together with a JLCPCB order, which saves one shipping and one carrier fee.
5. Save the files where the user keeps them, and report: cost per shop, replacements to approve, parts with little stock, parts without a confirmed price or stock, and parts with pads underneath that need a stencil, paste and a hot plate.

| Shop | Where to upload | File |
| --- | --- | --- |
| LCSC | lcsc.com/bom | csv, xls, xlsx; below 4 MB, 800 lines |
| DigiKey | myLists | csv, xls, xlsx; part number and quantity |
| Mouser | BOM tool | csv, xls, xlsx; below 4 MB; part number and quantity |
| Farnell | BOM tool | csv, xls, xlsx; below 2 MB, 1,000 lines |
| TME | Quick Buy | paste or import `symbol, quantity` |

DigiKey, TME and Farnell refuse automated price requests. Their prices and stock are `NOT CHECKED` until the user sees them in the cart.

## Steps

### 1. Portfolio Artifact Audit & Consolidated Pack Generation
Run the bundled zero-dependency packager across all target repos:
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/portfolio_procure.py" --qty <N> --vat 0.21 --out /tmp/procure-pack <repo1> <repo2> ...
```
Verify and resolve before quoting:
- **Missing manufacturing artifacts:** Every repo must have frozen `*_gerbers.zip`, `*_bom_jlc.csv`, `*_cpl_jlc.csv`, `assembly_parts.csv`, `order_lcsc.csv`, `order_elsewhere.csv`, enclosure `*.stl`, and (for EU AISLER/Eurocircuits) `*_odb.zip`. Fix source generators (inside Docker) and regenerate — never hand-edit generated files.
- **BOM hygiene bugs:** Inspect `portfolio_procure.py` warnings for:
  - Duplicate `LCSC Part #` rows (JLCPCB rejects or double-charges feeders; upload `jlc_dedup_boms/*.csv`).
  - Footprint-size strings (`C0603`, `C0805`, `C1206`, `C1812`) accidentally parsed as LCSC part numbers.
- **CPL parity & rotation check:** Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_project.py" <repo1> <repo2> ...`. Only `PASS` clears a board; `NOT CHECKED` blocks like a `FAIL`.

### 2. Classify Environmental, Material & Panel Constraints (Per Project)
Before opening vendor portals, lock the non-negotiable engineering spec per product:
- **PCB surface finish:**
  - `HASL Lead-Free`: indoor leaded/0805 boards (`1.2 mm` / `1.6 mm`).
  - `ENIG` (**mandatory**): outdoor/submerged corrosion resistance OR fine-pitch `LGA`/`WSON`/`BGA` pads.
  - Conformal coating: non-silicone polyurethane (PU) for outdoor boards (never silicone near VOC/gas sensors like `SGP41`/`SCD41`).
- **Enclosure 3D-print / CNC material:**
  - **Indoor low-voltage:** PETG or SLS/MJF PA12.
  - **Outdoor rooftop / gate (UV):** UV-stabilized ASA or MJF PA12 + UV clearcoat.
  - **Mains-voltage (230 VAC):** **UL94 V-0 mandatory** (PC-FR / PETG-V0 — check EU Craftcloud if JLC3DP lacks UL94 V-0 FDM).
  - **Submerged (IP68 / >= 5 m):** 100% infill ASA + internal epoxy seal (**NEVER nylon/PA12**, which absorbs water and swells) + CNC `SUS304` bezels.
- **Panel & PCBA tier traps to explicitly quote both ways:**
  - **Multi-board `panel` Gerbers:** Check `Different Design = 1` vs `Different Design = N` sub-boards (JLCPCB post-review surcharge risk on multi-design panels).
  - **Top-Only Economic PCBA vs Both-Sides Standard PCBA:** If a panel has `main` on Top-only and only 2–5 small passives/LEDs on Bottom of `ui`, quote **Top-only Economic PCBA** + hand-solder the few bottom parts (often saves `EUR 70–100+` per panel in Standard setup/stencil/fixture/double-sided fees).
  - **Standard-only parts:** Watch for WAGO SMD push-in terminals and `WS2812B` LEDs that force Standard PCBA — evaluate excluding them from Economic PCBA and hand-soldering from the consolidated DigiKey/Mouser cart.

### 3. Live Multi-Supplier Quoting via Playwright (China + EU — Never Guess!)
Open a visible browser window so the user can authenticate once across tabs, then upload **actual Gerbers/ODB++/BOMs/CPLs/STLs/STEPs** (never hand-typed estimates):

| Vendor | Region | What to Upload & Capture |
| --- | --- | --- |
| **JLCPCB** | China (DDP/IOSS) | Exact bare PCB (qty 5), Economic vs Standard PCBA, `Different Design` delta, OOS/shortage list, combined cart LT shipping. |
| **LCSC BOM Tool** | China | `lcsc_combined_qty<N>.csv` (manual-soldering SMD consolidation) — exact match rate, OOS/backorder lines, USD/EUR subtotal, LT shipping. |
| **PCBWay** | China | Benchmark 4L HASL-LF / ENIG bare PCB + SMT setup + DHL LT shipping. |
| **AISLER** | **EU (DE/NL)** | Upload `*_odb.zip` or `*_gerbers.zip` — 4L **ENIG included**, free EU shipping, **0% customs/brokerage** (often beats JLCPCB on 1–3× individual ENIG bare boards!). |
| **Eurocircuits** | **EU (BE/HU)** | Benchmark EU fast-turn proto pricing (21% LT VAT shown directly). |
| **JLC3DP & JLCCNC** | China | Exact STLs (MJF PA12, SLS PA12, FDM ASA) & STEPs (`SUS304`, `PTFE`, `Al 6061`) at Qty `N` + LT shipping. |
| **Craftcloud** | **EU Aggregator** | Exact STLs in `LT, EUR` — compare EU FDM PETG / ASA / SLS PA12 / **UL94 V-0 PC-FR** with **0% EU plastic duty** and 2–3 day EU delivery. |
| **TME Lithuania** | **EU (PL -> LT)** | Exact EU gross EUR stock/pricing + road courier (`EUR 5.90` net / `EUR 7.14` gross up to 15 kg, 2–3 days, zero customs). |
| **Mouser EU / DigiKey EU / Specialty** | EU DDP | Consolidated `external_consolidated_qty<N>.csv` (free DDP shipping to Lithuania from `EUR 75` at both, checked 2027-01; specialty connectors/piezos/antennas). |

### 4. EU/Lithuania Landed-Cost Comparison (Post-July-2026 Rules)
Compute exact landed EUR using `eu_landed_cost_eur()` from `${CLAUDE_PLUGIN_ROOT}/scripts/portfolio_procure.py`:
- **Intra-EU (AISLER, Eurocircuits, TME, Craftcloud EU):** `0%` duty, `EUR 0` brokerage, `21%` LT VAT.
- **China DDP / IOSS:** `0%` brokerage; `<= EUR 150` adds `EUR 3/category` flat duty; `> EUR 150` applies full TARIC (`0%` PCB/PCBA/ICs, **`6.5%` plastic 3D prints**, **`~2.7%` steel CNC**). Both add `EUR 2` handling per customs line (private buyers, since 2026-11-01) + `21%` VAT. Pass the number of tariff categories as `customs_lines`.
- **China DAP (DHL/FedEx unpaid):** adds `EUR 12–20` carrier customs brokerage per parcel — **always consolidate into minimum DDP parcels**.
- Present side-by-side tables comparing:
  1. **Option A: Full/Hybrid PCBA** (best for fine-pitch QFN/LGA/0402 & multi-board panels).
  2. **Option B: Manual Soldering** (bare PCBs + stencils + consolidated LCSC BOM + rework labor hours).
  3. **Optimal Split-Cart Strategy** (exact list of what to buy from JLCPCB vs AISLER vs LCSC vs Craftcloud EU vs TME vs DigiKey/Mouser/Seeed/Specialty to hit the lowest true landed EUR per working unit).

### 5. Pre-Spend Gate Reminder
Flag any project still at `G0/G1` or missing a `GO` memo in `product/reviews/`, and instruct the user to run `/hardware-product-os:check order` before confirming any vendor checkout.
