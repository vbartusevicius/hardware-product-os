---
name: check
description: The one command that checks a hardware project. Default - finds every released board and checks its parts, placement, schematic rules, netlist match, DRC report and panels in seconds. With "order" - adds the full independent pre-order GO/NO-GO review (hardware, 3D mechanics, waterproofing, supply, compliance, finance). Replaces gate-review, audit-3d-mechanics, audit-waterproofing and any separate parts audit.
argument-hint: "[project folder(s)] [boards | 3d | sealing | order]"
triggers:
  - user
  - model
---

Check `$ARGUMENTS` (default: the current project, mode `boards`). Every mode starts with step 1. Only `order` can clear a purchase.

| Mode | Steps | Use it |
| --- | --- | --- |
| `boards` (default) | 1 | after any board, BOM or release change |
| `3d` | 1 with `--live`, 2 | after enclosure or mounting changes |
| `sealing` | 1, 2, 3 | for outdoor, IP-rated or submerged products |
| `order` | 1 to 5 | before paying for PCB/PCBA, CNC, 3D prints, tooling or certification |

## 1. Boards and parts (always)

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_project.py" <project folder>
```

It finds all releases of the active variant itself and changes nothing. Pass several project folders, or their parent folder to check all of them. `--all-variants` adds older releases.

- For `3d`, `sealing` and `order`, add `--live`. It runs KiCad in the shared image: DRC now, instead of the report stored in the release, and the `3D & heights` column (missing or misplaced 3D models, parts taller than the layout plan's `placement.front_max_height` / `back_max_height`). Isolation-distance rules can make one board's DRC take several minutes; run it in the background.
- `Board = design` compares each board with its netlist, stored layout, part lists and connected boards, and a panel with its boards. If it has no netlist, build the project's netlists first.
- `WARN` lines do not change the result. Report them.
- Report the table as printed. `NOT CHECKED` blocks an order like a `FAIL` and is never reported as a pass.
- For each part it lists as unverified, offer to add it to the library as `${CLAUDE_PLUGIN_ROOT}/parts/README.md` describes (`scripts/jlc_part_fetch.py` drafts it; the pinout must come from the datasheet, never from the project being checked). A record counts for every project from then on.
- Do not fix the project unless the user asked for that.

## 2. 3D mechanics (`3d`, `sealing`, `order`)

For each 3D folder listed in step 1, run the audit in the project's CAD container (`cad` is the usual service name; `drun.py --list` shows it):

```bash
docker compose run --rm -T --entrypoint python3 -v "${CLAUDE_PLUGIN_ROOT}/scripts:/audit:ro" cad /audit/cad_audit.py <step_dir>
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cad_audit.py" --check-svg <drawings_dir>
```

Then have **`hardware-product-os:adversarial-hw-auditor`** check from the CAD source:
- every manufactured part is one solid;
- every PCB, sensor, battery and connector has a real physical load path to the chassis (floating or friction-only is a `FAIL`);
- no boss, screw or standoff sits in an O-ring groove, antenna keepout, acoustic moat or solder-tail zone;
- wall around inserts is at least 2.0 mm, screwdriver access exists, and each part can be inserted without collision;
- every button can be pressed through the finished case, with the datasheet's maximum pretravel and minimum switch height;
- every wire, plug and tool that the guide names fits its opening at its stated size, and can still be reached at the step where the guide uses it.

## 3. Waterproofing (`sealing`, and `order` for outdoor, IP-rated or submerged products)

Spawn **`hardware-product-os:sealing-waterproofing-engineer`** with the CAD sources, spec, sealing documents and the step 2 output. Its verdict is `WATERTIGHT_GO`, `CONDITIONAL_FIX` or `WILL_LEAK_FAIL`.

## 4. Independent reviewers (`order` only)

Sort every criterion into **pre-first-order** (electrical, assembly, supply, flashable firmware, operator safety) or **post-prototype bench** (only the prototype can measure it). Missing bench data does not block a first measurement prototype; an open pre-first-order `FAIL` does. Bench gates must pass before tooling, extra spins or production spend.

Read `product/state.yaml`, `product/economics.yaml` and the project's `AGENTS.md`. Then spawn these in parallel, each with exact paths, the variant and the step 1 and 2 output, so none repeats those runs:

1. **`hardware-product-os:adversarial-hw-auditor`**: the project's own test suites and release freshness, DRC exclusions and xfails, datasheet limits and pinouts net by net (step 1 does not prove these), isolation and safety, assembly paths, sensor physics, and flashable firmware for every MCU. Also:
   - each control followed from the printed label to the switch, the circuit value and the firmware action, in every operating mode;
   - wiring and assembly guides compared with the datasheets of the terminals and of the devices they connect to: ratings, wire sizes, torque, terminal names, and whether each measurement can be done at that step.
2. **`hardware-product-os:supply-chain-buyer`**: live stock, Basic/Extended counts, single-source and lifecycle risk, landed cost.
3. **`hardware-product-os:compliance-legal`**: EU directives, mains/HV liability, licences, trademarks.
4. **`hardware-product-os:finance-gtm-analyst`**: `product/economics.yaml` against the current BOM, with `VIABLE`, `MARGIN_RISK` or `REDESIGN_NEEDED`.

## 5. Memo (`order` only)

Keep disagreements and never downgrade a `FAIL`. Write `product/reviews/gate-<stage>-<YYYY-MM-DD>.md`:
- verdict: **`GO`** (no `FAIL` and nothing `NOT CHECKED`), **`CONDITIONAL-FIX`** (a bounded fix list) or **`NO-GO / KILL`**;
- the step 1 table, then `FAIL`, `RISK` and `PASS` items with evidence;
- cost and margin table, and the shortest fix list that reaches `GO`;
- pre-first-order and post-prototype gates listed separately.

Then update `product/state.yaml` with the memo path and blockers.
