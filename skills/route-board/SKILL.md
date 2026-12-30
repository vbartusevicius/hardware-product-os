---
name: route-board
description: Place and route a PCB in the right order - schematic rules, KiCadRoutingTools placer, FastRoute on the best placements, clean-up and DRC. Use it whenever a new board needs a layout, parts were added or must move, or a board has to be routed or routed again. Never call layout.py route, build.py --fresh or fastroute directly.
argument-hint: "<project folder> <board>"
triggers:
  - user
  - model
---

Place and route `$ARGUMENTS`. One script runs every step and stops at the first that fails:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route_board.py" <project folder> <board> [--variant v2]
```

| Situation | Add |
| --- | --- |
| New board, or a few new parts on an existing one | nothing |
| Place the whole board again | `--replace` (ask first: it discards the current placement and routing; the old layout is saved in `hardware/build/`) |
| Look at the placement before routing | `--place-only` |
| "no placement keeps the distances", or few candidates are left | `--placements 36` |
| Existing board that has no placement record | `--record` (changes nothing on the board) |

The script places the board 12 times, drops the placements that miss a distance of `placement.close`, routes the 6 most promising placements and keeps the one with the fewest faults, then vias, then track length. That takes several minutes, so run it in the background.

## Before a new board

Follow `${CLAUDE_PLUGIN_ROOT}/rules/eda-guardrails.md`. The board's `layout_<board>.yaml` holds the outline, keep-outs, zones and the locked parts whose place the enclosure decides: connectors, buttons, LEDs, displays, mounting holes. The placer decides everything else.

List **every** reserved area under `placement.keepouts` (`{ x0, y0, x1, y1, side: front | back | both }`): enclosure posts, clips, antennas, labels. The placer fills any area that is not listed. Without this list the script falls back to the project's own placer; write `keepouts: []` only after checking that nothing is reserved.

If the project's plan lists every part, give the unlocked ones `x: 0, y: 0, rot: 0`; the placer overwrites it.

## When a step stops

| Step | Do |
| --- | --- |
| Schematic rules | Fix the circuit. Do not place a board with a `FAIL`. |
| No usable placement, or parts overlap | Give the placer room: outline, zones, sides or locked parts. Do not type coordinates for passives. |
| Routing, unrouted or DRC | Improve the placement where it is congested and run with `--replace`, or allow more layers or time. Never relax a design rule. |

A passed run writes `<board>.placement.json` next to the stored layout. Commit it with the layout, and never write it by hand: a hook blocks routing without a matching record, and `/hardware-product-os:check` reports a released board without one as `NOT CHECKED`.

CellBridge has no placer of its own: `--replace` needs a stored board that already holds every part. Open Live Sonar places its boards inside its own build script, so this script does not run there. Use that build script, and keep the same order.

After routing, run `/hardware-product-os:check`.
