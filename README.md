# hardware-product-os

A plugin for **Claude Code** and **Devin** that helps take a hardware product from schematic to sale. It adds specialist agents, step-by-step skills, automatic guardrails, and a library of verified parts that catches wrong footprints, pinouts and rotations before you order boards.

## Check your projects

```
/hardware-product-os:check
```

This one command finds every released board in the project and checks it in seconds. It changes nothing.

| You type | What it checks |
| --- | --- |
| `check` | Part pads, rotation and placement; 8 schematic rules; the board against its netlist, stored layout, part lists and DRC report; cables between boards; panels |
| `check 3d` | The above, plus 3D models, part heights, solid parts, collisions and mounting |
| `check sealing` | The above, plus waterproofing |
| `check order` | Everything that applies, plus independent hardware, supply, compliance and finance reviewers, and a dated GO/NO-GO memo |

Without an AI session, for example in CI, run the default check as a script. Give it a project, or a folder that holds several:

```bash
python3 scripts/check_project.py /path/to/project          # reads the stored DRC reports
python3 scripts/check_project.py /path/to/project --live   # runs KiCad: DRC now, 3D models, part heights (needs Docker)
```

| Exit code | Meaning |
| --- | --- |
| `0` | PASS |
| `1` | FAIL |
| `2` | Usage error |
| `3` | NOT CHECKED: something could not be verified. This blocks an order like a FAIL. |

A PASS does not prove that the netlist itself uses the right pins or that ratings are sufficient. In `check order`, a reviewer looks at those.

## Install

### Claude Code

Add this to the project's `.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "hardware-product-os": {
      "source": {
        "source": "github",
        "repo": "vbartusevicius/hardware-product-os"
      }
    }
  },
  "enabledPlugins": {
    "hardware-product-os@hardware-product-os": true
  }
}
```

Then run once per clone, inside the project:

```bash
claude plugin install hardware-product-os@hardware-product-os --scope project
```

### Devin

```bash
devin plugins install vbartusevicius/hardware-product-os
```

For local development: `devin plugins install --local ./hardware-product-os`.

## What a project needs

Two data files:

- `product/state.yaml`: current stage, units built, gate criteria, open blockers, next action. `active_variant` tells the check which release to look at.
- `product/economics.yaml`: landed cost and gross margin at `qty_5`, `qty_50` and `qty_500`.

For the board check, each release folder under `hardware/releases/` needs `<board>.kicad_pcb`, `<board>_bom_jlc.csv` and `<board>_cpl_jlc.csv`. The schematic rules also need the KiCad netlist `<board>.net` anywhere in the project.

## Verified parts

[`parts/`](parts/README.md) holds one record per LCSC part number: JLCPCB's own pad positions plus the pinout from the datasheet. The check compares every pad on a board with it. A part verified once counts for all projects; a part that has not been verified is reported as `NOT CHECKED`.

To draft records for the new parts in a BOM (needs `pip install JLC2KiCadLib==1.3.2`), run this, then confirm each pinout as [`parts/README.md`](parts/README.md) describes:

```bash
python3 scripts/jlc_part_fetch.py --bom path/to/bom_jlc.csv
```

## Skills

Type `/hardware-product-os:<name>`.

| Skill | Use it to |
| --- | --- |
| `check` | Check boards, enclosures or a whole order |
| `route-board` | Place and route a board: tries 12 placements, routes the best 6 and keeps the winner |
| `product-pulse` | See the current stage, blockers and best next step |
| `design-change` | Carry one change through electronics, mechanics, firmware and cost |
| `challenge-design` | Question the design and propose simpler or bolder alternatives |
| `bom-cost-down` | Cut part, feeder-fee and assembly cost |
| `procure-pilot` | Prepare one product's order files and carts |
| `procure-portfolio` | Combine orders across products and compare suppliers in China and the EU; for hand soldering, one parts order with a file to upload per shop |
| `bench-bringup` | Plan first power-up and tests, and record measurements |
| `compliance-dossier` | Prepare CE, RED, EMC, RoHS and other EU paperwork |
| `launch-gtm` | Set prices and prepare the sales launch |
| `design-ui-ux` | Research and redesign the app or device interface |
| `craft-readme` | Write a product README |
| `docker-env` | Audit or run the project's Docker tools |

The purchasing skills always stop before payment.

## Agents

The skills call these; you can also ask for one by name.

| Agent | Role | Edits files | Model / effort |
| --- | --- | --- | --- |
| `adversarial-hw-auditor` | Independent check against datasheets before an order | No | opus / high |
| `sealing-waterproofing-engineer` | Waterproofing, O-rings, potting | No | opus / high |
| `first-principles-architect` | Challenges requirements and architecture | No | opus / high |
| `ee-designer` | Schematics, placement, routing, SPICE | Yes | opus / high |
| `mech-designer` | Enclosures, tolerances, manufacturability | Yes | session / high |
| `fw-dsp-engineer` | Firmware, DSP, FPGA, web UI | Yes | session / high |
| `compliance-legal` | EU rules, licences, trademarks | Yes | sonnet / high |
| `finance-gtm-analyst` | Cost, margin, pricing | Yes | sonnet / high |
| `supply-chain-buyer` | Stock, alternatives, order packs | Yes | sonnet / medium |
| `bench-test-engineer` | Bring-up, test jigs, measurements | Yes | sonnet / medium |
| `container-engineer` | Dockerfiles and compose services | Yes | sonnet / medium |
| `ui-ux-brand-designer` | Interface and brand direction | No | sonnet / medium |
| `readme-architect` | README structure and wording | No | sonnet / medium |

"No" means the agent has no file-editing tools. It can still run shell commands, which its audits need.

## Automatic guardrails

These hooks run by themselves:

| Hook | What it does |
| --- | --- |
| `session_brief.py` | Starts each session with the project's stage and blockers, the core laws from [`AGENTS.md`](AGENTS.md) and the paths of the [`rules/`](rules) files |
| `guard_generated_edits.py` | Blocks hand edits to generated files such as `.kicad_pcb` and release packs |
| `enforce_docker_first.py` | Blocks tools like `pytest`, `pio` or `kicad-cli` on the host when the project has Docker. Prefix with `HOST_OK=1` for USB flashing. |
| `require_placement.py` | Blocks routing a board whose placement was not made and checked by `route-board` |
| `stop_gate_check.py` | Points out changed design-rule files and leftover junk before finishing |

## Other scripts

```bash
python3 scripts/validate_product_repo.py /path/to/project     # are the two product files complete?
python3 scripts/readme_audit.py /path/to/project              # broken links, clarity, unproven claims
python3 scripts/portfolio_procure.py --qty 5 --vat 0.21 --out /tmp/procure-pack /path/to/project1 /path/to/project2
```

## Contributing

Run `python3 -m unittest discover -s tests` (standard library only). The conventions are at the end of [`AGENTS.md`](AGENTS.md#working-on-this-repository).
