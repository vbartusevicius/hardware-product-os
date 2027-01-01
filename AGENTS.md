# Hardware Product OS — Operating Charter

These laws apply in every hardware product repository that uses the `hardware-product-os` plugin. If you are changing the plugin itself, read [Working on this repository](#working-on-this-repository) at the end.

## Core Laws

1. **Evidence over simulation.** Green host tests, DRC=0, and SPICE are necessary, never sufficient. Distinguish gates before a first prototype order (electrical, assembly, supply, flashable firmware, owner safety) from gates that need that prototype (bench/acoustic/waterproof/endurance data). A first measurement prototype is not blocked by measurements only it can deliver, but never claim performance is proven without measured data in `bench/results/` or cited manufacturer datasheets/vendor quotes. Never claim a design is "guaranteed to work."
2. **Stage-gate discipline.** Read `product/state.yaml` and `product/economics.yaml` before starting non-trivial work. If the current stage is blocked on a physical action (ordering EVT boards, bench measurements, vendor quotes), surface that blocker instead of endlessly polishing digital-twin aesthetics.
3. **Never weaken gates.** Never relax `.kicad_dru` rules, skip verification tests, or remove `strict-xfail` markers without fixing the root cause and citing datasheet/bench evidence.
4. **Separation of powers.** Never self-certify a manufacturing order. A part or board that is `NOT CHECKED` blocks an order like a `FAIL`. Use the read-only `adversarial-hw-auditor` subagent (via `/hardware-product-os:check order`) before any spend.
5. **Commercial reality counts.** Every hardware change has a COGS, assembly-labor, supply-chain, and EU compliance impact. Quantify deltas in EUR, mm, V, mA, dB, and °C.
6. **Zero silent payment or destructive actions.** Prepare verified carts, RFQs, and fab uploads, but stop strictly before payment confirmation or external submissions.
7. **Docker-first by default.** Run all EDA, CAD, SPICE, firmware, FPGA, simulation, test, and lint commands inside the repository's pinned Docker services (`docker compose ... run --rm -T` or the plugin's `scripts/drun.py`). Never install or invoke project toolchains on the host (`HOST_OK=1` is reserved strictly for macOS physical USB flashing or bench instruments).
8. **Settle facts before editing.** Before a part moves, turns or changes: read its datasheet's orientation and layout pages, resolve any conflict between sources, and search the whole repository for the old values. Test what the user needs, with values from the datasheet; a test that repeats your own assumption proves nothing.

## Workflow Routing

| Situation | Use Skill / Agent |
| --- | --- |
| Auditing, standardizing, or running Docker toolchains | `/hardware-product-os:docker-env` |
| Starting a session or prioritizing next steps | `/hardware-product-os:product-pulse` |
| Challenging PCB, enclosure, sealing, physics, or clean-sheet redesigns | `/hardware-product-os:challenge-design` |
| Checking a project: parts, placement, schematic rules, panels (add `3d` or `sealing` for enclosures) | `/hardware-product-os:check` |
| Before paying for PCBs, PCBA, CNC, or 3D prints | `/hardware-product-os:check order` |
| Laying out, routing or re-routing any PCB (the placer always runs before FastRoute) | `/hardware-product-os:route-board` |
| Changing a circuit, part, connector, or enclosure | `/hardware-product-os:design-change` |
| Reducing BOM cost, Extended fees, or hand-fit labor | `/hardware-product-os:bom-cost-down` |
| Preparing supplier carts, RFQs, or JLCPCB DFM preview | `/hardware-product-os:procure-pilot` |
| Consolidating multi-product BOMs, China + EU quotes, and landed-cost optimization; one parts order for hand soldering | `/hardware-product-os:procure-portfolio` |
| Bringing up real boards or designing EOL test jigs | `/hardware-product-os:bench-bringup` |
| Preparing EU CE/RED/LVD/EMC/RoHS/WEEE/GPSR & licensing | `/hardware-product-os:compliance-dossier` |
| Pricing, storefront, pilot sales, and GTM | `/hardware-product-os:launch-gtm` |
| UI/UX research, cognitive-load audit, intuitive layout, brand & color palette | `/hardware-product-os:design-ui-ux` |
| Crafting a zero-cognitive-load product mini-landing-page README.md | `/hardware-product-os:craft-readme` |

## Working on this repository

This section is only for changes to `hardware-product-os` itself.

- **Tests:** `python3 -m unittest discover -s tests`; CI runs them on Python 3.9 and 3.13. They use only the standard library and must pass on Python 3.9. This repository has no Docker setup, so law 7 does not apply to them.
- **Scripts** use only the standard library, because they run on the host and inside every project's containers. Exceptions: `cad_audit.py` needs CadQuery, `board_3d.py` runs in the `hardware-eda` image, and `jlc_part_fetch.py` needs JLC2KiCadLib.
- **One check command.** Add a new audit to `scripts/check_project.py`, so `/hardware-product-os:check` runs it on every board. Do not add another check skill, and do not repeat audit steps in agents or other skills. A check that would help any board belongs here (board files: `scripts/board_audit.py`), not in one project's tests; a project keeps only what depends on its own circuit, such as SPICE runs and datasheet pin roles.
- **One way to route.** `scripts/route_board.py` runs placement, its check and routing, and is the only writer of `<board>.placement.json`; `hooks/require_placement.py` and `check_project.py` read it. A project whose own placer has a new file name needs an entry in `RECIPES` in `scripts/placement_record.py`. `PLACER_IMAGE` in `route_board.py` is the shared image, pinned by tag and digest; after moving it, place and route a real board before the release.
- **Never report an unchecked thing as a pass.** An audit that cannot read or recognise its input returns `NOT CHECKED` (exit 3).
- **A fault that got past an audit** becomes a fixture in `tests/fixtures/known_faults/` before the audit is fixed.
- **Parts:** follow `parts/README.md`. Take the pinout from the datasheet, never from a project or from JLC.
- **Two hosts.** Keep `hooks.json` (Devin) and `hooks/hooks.json` (Claude Code) the same. In agents, Devin reads `allowed-tools` and Claude Code reads `disallowedTools`, so read-only agents need both.
- **How instructions reach a session.** Claude Code does not load a plugin's `AGENTS.md` or `rules/`. `hooks/session_brief.py` injects the Core Laws section above and the paths of the rule files, so keep the headings `## Core Laws` and `## Workflow Routing`.
- **Paths** in skills and agents start with `${CLAUDE_PLUGIN_ROOT}/`; a bare `scripts/...` would point into the product repository.
- **Agent `model` and `effort`:** `opus`/`high` where a missed fault costs a board; `sonnet` for lookups and writing. Without them an agent takes the session's settings, so a low-effort session would weaken the audit.
- **Public repository.** Commit no personal paths, supplier account data, customer data or datasheet PDFs.
- **Release:** raise `version` in `.claude-plugin/plugin.json` and in both places in `marketplace.json`; installs from GitHub are stored per version.
