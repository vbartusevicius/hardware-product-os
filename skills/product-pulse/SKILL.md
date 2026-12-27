---
name: product-pulse
description: Audit current product stage, open physical/commercial blockers, and unit-economics health; update product/state.yaml with the next highest-leverage move.
argument-hint: "[--portfolio | variant]"
triggers:
  - user
  - model
---

Run a concise, evidence-driven **Product Pulse** check for the active repository (or across sibling hardware repos when `--portfolio` is passed).

## Steps

1. Read `product/state.yaml`, `product/economics.yaml`, `AGENTS.md`, and the last 10 git commits (`git log -10 --oneline`).
2. Check whether recent commits moved the product closer to a **physical or commercial gate** (EVT order, bench evidence in `bench/results/`, vendor quotes, compliance, pilot sales) or stayed inside digital-twin refactoring.
3. Verify the status of every exit criterion for the current stage in `product/state.yaml`:
   - Confirm each cited evidence path actually exists and is current.
   - Downgrade any criterion claiming PASS without committed evidence.
4. Check `product/economics.yaml` health:
   - Flag if `qty_50` gross margin is below 45% (target 55%), if Extended-part count is high, or if hand-fit labor dominates COGS.
5. Update `product/state.yaml` (`last_pulse_date`, `open_blockers`, `next_action`) if anything changed.

## Output

Present a compact executive dashboard:
- **Stage & Gate Progress** (`X / Y` criteria verified)
- **Digital-Polish Drift Check** (`HEALTHY | DRIFTING` + why)
- **Unit Economics Snapshot** (COGS @ 5 / 50 / 500, target retail, gross margin %)
- **Top 3 Blockers** (with exact skill to invoke next, e.g. `/hardware-product-os:check order` or `/hardware-product-os:procure-pilot`)
